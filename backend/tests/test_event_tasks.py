"""When-X-then tasks: a task waits for something (a reply from someone you're waiting on,
a watched page changing) instead of a time. When it happens the task runs once, as any
scheduled run: reading only, anything that acts waits for approval, and nothing from the
email or the page goes into its prompt."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests import test_google
from tests.conftest import login, make_user
from tests.test_google import FakeGoogle, connect
from tests.test_watchers import FakeWeb, _make, _tick, web  # noqa: F401
from vero.api import chief
from vero.models import Message, ScheduledTask, TaskRun
from vero.services import tasks as svc

settings, fake = test_google.settings, test_google.fake


async def _drain(app: FastAPI) -> None:
    await asyncio.gather(*list(app.state.tasks._tasks))


def _ada(c: TestClient, email: str | None = "ada@example.com") -> str:
    body = {"who": "Ada", "what": "the contract", **({"email": email} if email else {})}
    return str(c.post("/api/follow-ups", json=body).json()["id"])


def _when(c: TestClient, typ: str, ref: str, **extra: object) -> dict[str, object]:
    r = c.post(
        "/api/tasks",
        json={"prompt": "draft a thank-you note", "model": "fake:echo",
              "when": {"type": typ, "id": ref, **extra}},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    return dict(r.json())


async def test_a_reply_runs_the_task_once(
    app: FastAPI, owner: TestClient, fake: FakeGoogle
) -> None:
    chief._last_check.clear()
    connect(owner, fake, ["email"])
    fake.senders = set()  # no one has emailed yet
    fid = _ada(owner)
    t = _when(owner, "reply", fid)
    assert t["kind"] == "event" and t["next_run_at"] is None and t["enabled"]
    assert t["schedule_label"] == "When Ada replies"
    assert t["trigger"] == {"type": "reply", "id": fid, "repeat": False}
    assert await app.state.tasks.tick() == []  # waiting: no time to run at

    # The regular check looks only while a task waits, and finds no reply yet.
    assert await app.state.tasks.check_replies() != []
    assert await app.state.tasks.tick() == []

    fake.senders = {"ada@example.com"}  # the next regular check notices her reply
    later = datetime.now(UTC) + svc.REPLY_CHECK + timedelta(seconds=1)
    assert await app.state.tasks.check_replies(later) != []
    assert await app.state.tasks.tick() == [t["id"]]
    await _drain(app)
    row = owner.get("/api/tasks").json()[0]
    assert row["last_run"]["trigger"] == "event" and row["last_run"]["status"] == "ok"
    assert row["enabled"] is False and row["next_run_at"] is None  # once, then done
    with app.state.db.session() as db:
        task = db.get(ScheduledTask, t["id"])
        assert task is not None
        asked = [m.content for m in db.query(Message).filter_by(
            conversation_id=task.conversation_id, role="user")]  # fmt: skip
    assert "because of: When Ada replies" in asked[0]
    assert not [q for q in fake.requests if "/messages/" in q.url.path]  # never opened
    assert fake.sent == []
    assert await app.state.tasks.tick() == []


async def test_the_regular_check_only_looks_for_people_waited_on(
    app: FastAPI, owner: TestClient, fake: FakeGoogle
) -> None:
    connect(owner, fake, ["email"])
    fake.senders = set()
    _ada(owner)  # a follow-up, but no task waits on it
    runner = app.state.tasks
    assert await runner.check_replies() == []
    assert not [q for q in fake.requests if q.url.path.endswith("/messages")]

    make_user(app, "bea", "correct horse battery staple bea")
    bea = login(app, "bea", "correct horse battery staple bea")
    _when(bea, "reply", _ada(bea))
    runner._replies_checked = None
    with app.state.db.session() as db:
        bea_id = db.query(ScheduledTask).one().user_id
    assert await runner.check_replies() == [bea_id]
    assert await runner.check_replies() == []  # not again for 30 minutes
    later = datetime.now(UTC) + svc.REPLY_CHECK + timedelta(seconds=1)
    assert await runner.check_replies(later) == [bea_id]


def test_only_your_own_follow_ups_and_watchers(app: FastAPI, owner: TestClient) -> None:
    make_user(app, "bea", "correct horse battery staple bea")
    bea = login(app, "bea", "correct horse battery staple bea")
    theirs = _ada(bea)
    for body in (
        {"type": "reply", "id": theirs},
        {"type": "watcher", "id": theirs},
        {"type": "reply", "id": _ada(owner, email=None)},  # no address: can't notice
        {"type": "mail", "id": theirs},
    ):
        r = owner.post("/api/tasks", json={"prompt": "x", "when": body})
        assert r.status_code in (400, 422), (body, r.text)
    both = owner.post(
        "/api/tasks",
        json={"prompt": "x", "schedule": "every day at 7", "when": {"type": "reply", "id": theirs}},
    )
    assert both.status_code == 400
    assert owner.get("/api/tasks").json() == []


async def test_closing_the_follow_up_stops_the_wait(app: FastAPI, owner: TestClient) -> None:
    a, b = _ada(owner), _ada(owner)
    ta, tb = _when(owner, "reply", a), _when(owner, "reply", b)
    owner.patch(f"/api/follow-ups/{a}", json={"done": True})
    owner.delete(f"/api/follow-ups/{b}")
    rows = {r["id"]: r for r in owner.get("/api/tasks").json()}
    assert not rows[ta["id"]]["enabled"] and not rows[tb["id"]]["enabled"]
    # A waiting task's event can't be swapped for a schedule.
    r = owner.patch(f"/api/tasks/{ta['id']}", json={"schedule": "every day at 7"})
    assert r.status_code == 400
    r = owner.patch(f"/api/tasks/{ta['id']}", json={"prompt": "something else"})
    assert r.status_code == 200 and r.json()["schedule_label"] == "When Ada replies"


async def test_a_watched_page_runs_its_task(
    app: FastAPI,
    owner: TestClient,
    web: FakeWeb,  # noqa: F811
) -> None:
    url = "https://shop.example/item"
    web.pages[url] = "<p>Sold out</p>"
    w = _make(owner, url=url)
    once = _when(owner, "watcher", w["id"])
    every = _when(owner, "watcher", w["id"], repeat=True)
    assert once["schedule_label"] == f"When {w['name']} changes"
    await _tick(app)  # the first look is the baseline: no event
    assert await app.state.tasks.tick() == []

    web.pages[url] = "<p>Back in stock</p>"
    await _tick(app, w["id"])
    assert sorted(await app.state.tasks.tick()) == sorted([once["id"], every["id"]])
    await _drain(app)
    rows = {r["id"]: r for r in owner.get("/api/tasks").json()}
    assert not rows[once["id"]]["enabled"] and rows[every["id"]]["enabled"]
    with app.state.db.session() as db:
        msgs = [m.content for m in db.query(Message).filter_by(role="user")]
    assert msgs and not any("Back in stock" in m for m in msgs)  # page text stays out

    web.pages[url] = "<p>Sold out again</p>"
    await _tick(app, w["id"])
    assert await app.state.tasks.tick() == [every["id"]]
    await _drain(app)
    with app.state.db.session() as db:
        assert db.query(TaskRun).filter_by(task_id=every["id"]).count() == 2

    owner.delete(f"/api/watchers/{w['id']}")
    rows = {r["id"]: r for r in owner.get("/api/tasks").json()}
    assert not rows[every["id"]]["enabled"]


async def test_run_now_does_not_use_up_a_waiting_task(app: FastAPI, owner: TestClient) -> None:
    t = _when(owner, "reply", _ada(owner))
    assert owner.post(f"/api/tasks/{t['id']}/run").json()["status"] == "ok"
    row = owner.get("/api/tasks").json()[0]
    assert row["enabled"] and row["next_run_at"] is None
