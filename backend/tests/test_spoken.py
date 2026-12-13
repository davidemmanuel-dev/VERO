"""Spoken turns: a call, Hey Vero or the mic get a short, fast reply meant for the ear."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_chat import fake, new_chat, send
from tests.test_providers import FakeSDKClient, result


def test_a_spoken_turn_is_fast_and_talks_like_a_call(app: FastAPI, owner: TestClient) -> None:
    f = fake(app)
    cid = new_chat(owner, model="fake:echo", mode="deep")
    owner.put("/api/settings/chat.self_check", json={"value": "deep"})
    events = send(owner, cid, "yo what's good", spoken=True)
    req = f.requests[-1]
    # No thinking pass, low effort, the deep budget isn't used.
    assert req.thinking == {"type": "disabled"} and req.effort == "low"
    assert req.max_budget_usd == app.state.settings.max_budget_usd
    assert req.user_message.startswith("<voice_call>")
    assert req.user_message.endswith("yo what's good")
    assert "no Markdown" in req.user_message
    assert not [e for e in events if e[0] in ("checking", "self_check")]
    # The note goes to the model only: the chat keeps what was said.
    msgs = owner.get(f"/api/chats/{cid}").json()["messages"]
    assert msgs[-2]["content"] == "yo what's good"
    assert msgs[-1].get("self_check") in (None, {})
    # The user's name for calls is what Vero uses out loud, else the username.
    assert "The user, " in req.user_message
    owner.put("/api/notifications/settings", json={"call_name": "Jordan"})
    send(owner, cid, "hey", spoken=True)
    assert "The user, Jordan," in f.requests[-1].user_message

    # Typing again is a normal turn in the chat's own mode.
    send(owner, cid, "write it out")
    assert f.requests[-1].effort == "high" and "<voice_call>" not in f.requests[-1].user_message


def test_a_spoken_turn_keeps_the_chosen_claude_model(app: FastAPI, owner: TestClient) -> None:
    claude, _ = app.state.registry.resolve("claude:claude-sonnet-5-5")
    made: list[FakeSDKClient] = []

    def factory(options: Any) -> FakeSDKClient:
        c = FakeSDKClient(options, [result(result="Hey! Doing well, you?")])
        made.append(c)
        return c

    claude._client_factory = factory
    cid = new_chat(owner, model="claude:claude-sonnet-5-5", mode="auto")
    send(owner, cid, "how you doing", spoken=True)
    opts = made[0].options  # the reply (a title is written afterwards)
    # Not moved down to the smallest model, and the Auto router isn't consulted.
    assert opts.model == "claude-sonnet-5-5"
    assert opts.thinking == {"type": "disabled"} and opts.effort == "low"


def test_spoken_must_be_a_yes_or_no(owner: TestClient) -> None:
    cid = new_chat(owner, model="fake:echo")
    r = owner.post(f"/api/chats/{cid}/messages", json={"content": "x", "spoken": "loud"})
    assert r.status_code == 422
