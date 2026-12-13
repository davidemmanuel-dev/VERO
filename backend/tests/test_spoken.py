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


def test_a_spoken_turn_uses_the_voice_model_you_choose(app: FastAPI, owner: TestClient) -> None:
    claude, _ = app.state.registry.resolve("claude:claude-opus-5-5")
    made: list[FakeSDKClient] = []

    def factory(options: Any) -> FakeSDKClient:
        c = FakeSDKClient(options, [result(result="Hey!")])
        made.append(c)
        return c

    claude._client_factory = factory
    cid = new_chat(owner, model="claude:claude-opus-5-5", mode="think")
    # Nothing chosen: the chat's own model, spoken or typed.
    send(owner, cid, "how you doing", spoken=True)
    assert made[0].options.model == "claude-opus-5-5"
    # Settings > Voice > Model for spoken replies: spoken turns only.
    r = owner.put("/api/settings/voice.model", json={"value": "claude:claude-haiku-5-5"})
    assert r.is_success
    made.clear()
    send(owner, cid, "quick one", spoken=True)
    assert made[0].options.model == "claude-haiku-5-5"
    made.clear()
    send(owner, cid, "and typed?")
    assert made[0].options.model == "claude-opus-5-5"


def _claude(app: FastAPI, reply: str = "Hey!") -> list[FakeSDKClient]:
    claude, _ = app.state.registry.resolve("claude:claude-opus-5-5")
    made: list[FakeSDKClient] = []

    def factory(options: Any) -> FakeSDKClient:
        c = FakeSDKClient(options, [result(result=reply)])
        made.append(c)
        return c

    claude._client_factory = factory
    return made


def test_a_spoken_reply_starts_claude_for_the_next_turn(app: FastAPI, owner: TestClient) -> None:
    made = _claude(app)
    cid = new_chat(owner, model="claude:claude-opus-5-5", mode="think")
    send(owner, cid, "how you doing", spoken=True)
    # Started for the next turn: same setup, resuming this turn's session, no message yet.
    spare = [
        c for c in made if c.options.resume == "sess-123" and c.options.include_partial_messages
    ]
    assert len(spare) == 1 and spare[0].prompts == []
    # Its tools reach no turn until one claims it.
    ask = spare[0].options.can_use_tool
    assert ask is not None
    denied = owner.portal.call(ask, "mcp__vero__nothing", {}, None)  # type: ignore[union-attr]
    assert "No turn is running" in denied.message
    # The next spoken turn runs in it, and starts one for the turn after.
    send(owner, cid, "what's next", spoken=True)
    assert spare[0].prompts and spare[0].prompts[0].endswith("what's next")
    assert not [c for c in made if c is not spare[0] and "what's next" in "".join(c.prompts)]
    # The claiming turn's own tools answer now.
    denied = owner.portal.call(ask, "mcp__vero__nothing", {}, None)  # type: ignore[union-attr]
    assert "not available in this chat" in denied.message


def test_a_typed_turn_starts_nothing_ahead(app: FastAPI, owner: TestClient) -> None:
    made = _claude(app)
    cid = new_chat(owner, model="claude:claude-opus-5-5", mode="think")
    send(owner, cid, "typed")
    assert not [c for c in made if c.options.resume == "sess-123"]


def test_an_unused_pre_start_stops_itself(
    app: FastAPI, owner: TestClient, monkeypatch: Any
) -> None:
    import asyncio
    import time

    from vero.providers import claude as claude_mod

    monkeypatch.setattr(claude_mod, "SPARE_IDLE_S", 0.2)
    _claude(app)
    provider, _ = app.state.registry.resolve("claude:claude-opus-5-5")
    cid = new_chat(owner, model="claude:claude-opus-5-5", mode="think")
    send(owner, cid, "hi", spoken=True)
    assert len(provider._spares) == 1
    deadline = time.monotonic() + 5
    while provider._spares and time.monotonic() < deadline:
        owner.portal.call(asyncio.sleep, 0.05)
    assert provider._spares == {}
    # A turn that doesn't match (here: typed, another setup) stops the conversation's spare.
    send(owner, cid, "again", spoken=True)
    assert len(provider._spares) == 1
    send(owner, cid, "now typed")
    assert provider._spares == {}
