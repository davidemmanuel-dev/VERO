"""Resumable replies: a reply runs on its own, a dropped connection can pick it up again
from the last event it saw, only Stop ends it early, and only its owner can follow it."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import login, make_user, parse_sse
from tests.test_chat import fake, new_chat
from vero.services.replies import ReplyHub

LONG = "tell me a long story " * 6  # many 8-character chunks: a reply that takes a while


def _ids(text: str) -> list[int]:
    return [int(line[3:]) for line in text.splitlines() if line.startswith("id: ")]


def _first_events(c: TestClient, cid: str, content: str, until: str) -> list[str]:
    """Send a message, read events until `until`, then drop the connection."""
    seen: list[str] = []
    with c.stream("POST", f"/api/chats/{cid}/messages", json={"content": content}) as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("event: "):
                seen.append(line[7:])
                if seen[-1] == until:
                    break
    return seen


def _wait(c: TestClient, cid: str, streaming: bool, tries: int = 200) -> dict[str, Any]:
    for _ in range(tries):
        d = c.get(f"/api/chats/{cid}").json()
        if d["streaming"] is streaming:
            return dict(d)
        time.sleep(0.02)
    raise AssertionError(f"streaming never became {streaming}")


def test_events_are_numbered_and_can_be_replayed(owner: TestClient) -> None:
    cid = new_chat(owner)
    r = owner.post(f"/api/chats/{cid}/messages", json={"content": "hello"})
    events = parse_sse(r.text)
    ids = _ids(r.text)
    assert ids == list(range(1, len(events) + 1))
    assert events[0][0] == "start" and events[-1][0] == "done"

    again = owner.get(f"/api/chats/{cid}/stream", params={"after": 0})
    assert again.status_code == 200
    assert parse_sse(again.text) == events  # the same reply, from the start

    tail = owner.get(f"/api/chats/{cid}/stream", params={"after": ids[-3]})
    assert _ids(tail.text) == ids[-2:] and parse_sse(tail.text) == events[-2:]

    by_header = owner.get(f"/api/chats/{cid}/stream", headers={"last-event-id": str(ids[-2])})
    assert parse_sse(by_header.text) == events[-1:]

    nothing_new = owner.get(f"/api/chats/{cid}/stream", params={"after": ids[-1]})
    assert nothing_new.status_code == 200 and parse_sse(nothing_new.text) == []
    assert owner.get(f"/api/chats/{cid}").json()["streaming"] is False


def test_a_dropped_connection_does_not_stop_the_reply(app: FastAPI, owner: TestClient) -> None:
    fake(app).delay = 0.02
    cid = new_chat(owner)
    seen = _first_events(owner, cid, LONG, until="delta")
    assert seen[0] == "start" and seen[-1] == "delta"
    assert owner.get(f"/api/chats/{cid}").json()["streaming"] is True

    # A second message waits for this one, as before.
    busy = owner.post(f"/api/chats/{cid}/messages", json={"content": "again"})
    assert busy.status_code == 409

    # Pick it up again after the events already seen.
    rest = owner.get(f"/api/chats/{cid}/stream", params={"after": len(seen)})
    events = parse_sse(rest.text)
    assert events[0][0] == "delta" and events[-1][0] == "done"
    assert _ids(rest.text)[0] == len(seen) + 1
    deltas = [str(d["text"]) for e, d in events if e == "delta"]

    d = _wait(owner, cid, streaming=False)
    reply = d["messages"][-1]
    assert reply["role"] == "assistant" and reply["status"] == "complete"
    assert reply["content"] == f"Echo: {LONG} (history=0)"
    assert reply["content"].endswith("".join(deltas))  # nothing lost, nothing repeated


def test_stop_keeps_what_was_written(app: FastAPI, owner: TestClient) -> None:
    fake(app).delay = 0.05
    cid = new_chat(owner)
    _first_events(owner, cid, LONG, until="delta")
    assert owner.post(f"/api/chats/{cid}/stop").status_code == 204

    d = _wait(owner, cid, streaming=False)
    reply = d["messages"][-1]
    assert reply["status"] == "stopped"
    assert reply["content"] and len(reply["content"]) < len(f"Echo: {LONG}")

    replay = parse_sse(owner.get(f"/api/chats/{cid}/stream").text)
    assert replay[-1][0] == "stopped"
    # Stopping again, or a chat with no reply running, is harmless.
    assert owner.post(f"/api/chats/{cid}/stop").status_code == 204
    # The chat takes a new message straight away.
    fake(app).delay = 0
    r = owner.post(f"/api/chats/{cid}/messages", json={"content": "next"})
    assert parse_sse(r.text)[-1][0] == "done"


def test_no_reply_to_follow(owner: TestClient) -> None:
    cid = new_chat(owner)
    r = owner.get(f"/api/chats/{cid}/stream")
    assert r.status_code == 204
    assert owner.get(f"/api/chats/{cid}").json()["streaming"] is False
    assert owner.get("/api/chats/nochat123/stream").status_code == 404


def test_only_the_owner_can_follow_or_stop(app: FastAPI, owner: TestClient) -> None:
    fake(app).delay = 0.05
    cid = new_chat(owner)
    _first_events(owner, cid, LONG, until="start")
    make_user(app, "member")
    member = login(app, "member")
    assert member.get(f"/api/chats/{cid}/stream").status_code == 404
    assert member.post(f"/api/chats/{cid}/stop").status_code == 404
    assert member.get(f"/api/chats/{cid}").status_code == 404
    # The reply went on regardless.
    rest = parse_sse(owner.get(f"/api/chats/{cid}/stream", params={"after": 1}).text)
    assert rest[-1][0] == "done"


def test_a_stop_needs_csrf(app: FastAPI, owner: TestClient) -> None:
    cid = new_chat(owner)
    token = owner.headers.pop("x-csrf-token")
    try:
        assert owner.post(f"/api/chats/{cid}/stop").status_code == 403
    finally:
        owner.headers["x-csrf-token"] = token


# -- the hub on its own ----------------------------------------------------------------


async def _slow(release: asyncio.Event) -> AsyncIterator[dict[str, Any]]:
    yield {"event": "start", "data": {}}
    await release.wait()
    yield {"event": "done", "data": {}}


async def test_idle_streams_send_heartbeats_and_late_followers_catch_up() -> None:
    hub = ReplyHub()
    release = asyncio.Event()
    job = hub.start("u1", "c1", _slow(release))
    seen: list[Any] = []

    async def follow() -> None:
        async for item in hub.follow(job, 0, heartbeat=0.01):
            seen.append(item if item is None else item[1]["event"])
            if seen.count(None) >= 2:
                release.set()

    await asyncio.wait_for(follow(), timeout=5)
    assert seen[0] == "start" and seen[-1] == "done" and None in seen
    # Someone arriving after the end still gets everything.
    late = [item async for item in hub.follow(job, 0)]
    assert [ev["event"] for _, ev in late if ev] == ["start", "done"]
    assert hub.get("u2", "c1") is None  # another person's reply is invisible


async def test_a_failing_stream_ends_with_an_error_event() -> None:
    async def broken() -> AsyncIterator[dict[str, Any]]:
        yield {"event": "start", "data": {}}
        raise RuntimeError("boom")

    hub = ReplyHub()
    job = hub.start("u1", "c1", broken())
    events = [ev["event"] async for item in hub.follow(job) if item for _, ev in [item]]
    assert events == ["start", "error"]
    assert not hub.running("u1", "c1")


async def test_shutdown_stops_running_replies() -> None:
    hub = ReplyHub()
    job = hub.start("u1", "c1", _slow(asyncio.Event()))
    await asyncio.sleep(0)
    await hub.shutdown()
    assert job.done and job.events[-1]["event"] == "stopped"
