"""Private tasks and reviews: written by the local model, nothing leaves the server.

A private task runs in a private chat, so the private-chat rules apply: the local model
only, no tools, sensitive memories readable, and no cloud fallback when the local model
is missing. A review sent to a cloud model never lists private chats' titles.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests import test_private
from tests.test_private import LOCAL_ID, CloudSpy, LocalModel, NetworkGuard
from vero.models import Conversation, ScheduledTask, User
from vero.services import reviews

# The private-chat tests' fixtures: a server with a stand-in local model.
local, papp, powner = test_private.local, test_private.papp, test_private.powner


def _uid(app: FastAPI) -> str:
    with app.state.db.session() as db:
        u = db.query(User).filter_by(username="owner").one()
        return str(u.id)


def _private_task(c: TestClient, **extra: object) -> dict[str, object]:
    r = c.post(
        "/api/tasks",
        json={
            "schedule": "every day at 07:00",
            "prompt": "Remind me what I take each morning.",
            "private": True,
            **extra,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def test_a_private_task_makes_zero_outbound_calls(
    powner: TestClient, papp: FastAPI, local: LocalModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    powner.post("/api/memory", json={"content": "Takes metformin daily", "sensitive": True})
    # Tools and a cloud model asked for are dropped: a private task has neither.
    t = _private_task(powner, tools=["web_search"], model="fake:echo")
    assert t["private"] is True and t["tools"] == [] and t["model"] is None

    net = NetworkGuard(monkeypatch)
    cloud = CloudSpy(papp, monkeypatch)
    r = powner.post(f"/api/tasks/{t['id']}/run")
    assert r.status_code == 200 and r.json()["status"] == "ok", r.text
    assert r.json()["output"] == "Local answer."
    powner.portal.call(papp.state.chat.wait_for_background)  # type: ignore[attr-defined]

    assert net.calls == [] and cloud.calls == []
    assert local.bodies and all(b["model"] == "llama3" for b in local.bodies)
    assert all("tools" not in b for b in local.bodies)
    assert any("Takes metformin daily" in json.dumps(b) for b in local.bodies)
    with papp.state.db.session() as db:
        task = db.get(ScheduledTask, t["id"])
        assert task is not None and task.conversation_id
        conv = db.get(Conversation, task.conversation_id)
        assert conv is not None and conv.private and conv.model == LOCAL_ID


def test_no_local_model_fails_the_run_and_never_uses_the_cloud(
    powner: TestClient, papp: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = _private_task(powner)
    # The local model goes away (Ollama stopped or removed from the settings).
    monkeypatch.setattr(papp.state.registry, "private_model", lambda *a, **k: None)
    monkeypatch.setattr(papp.state.registry, "is_local", lambda *a, **k: False)
    cloud = CloudSpy(papp, monkeypatch)
    r = powner.post(f"/api/tasks/{t['id']}/run")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "error" and "local model" in r.json()["error"]
    assert cloud.calls == []
    # And no new private task can be made meanwhile.
    r = powner.post(
        "/api/tasks", json={"schedule": "every day at 08:00", "prompt": "x", "private": True}
    )
    assert r.status_code == 400 and "local model" in r.json()["detail"]


def test_private_needs_a_local_model(owner: TestClient) -> None:
    r = owner.post(
        "/api/tasks", json={"schedule": "every day at 07:00", "prompt": "x", "private": True}
    )
    assert r.status_code == 400 and "local model" in r.json()["detail"]
    t = owner.post("/api/tasks", json={"schedule": "every day at 07:00", "prompt": "x"}).json()
    assert t["private"] is False
    r = owner.patch(f"/api/tasks/{t['id']}", json={"private": True})
    assert r.status_code == 400 and "local model" in r.json()["detail"]


def test_flipping_private_starts_a_new_chat(powner: TestClient, papp: FastAPI) -> None:
    r = powner.post("/api/tasks", json={"schedule": "every day at 07:00", "prompt": "Hi"})
    t = r.json()
    assert powner.post(f"/api/tasks/{t['id']}/run").json()["status"] == "ok"
    first = powner.get("/api/tasks").json()[0]["conversation_id"]

    r = powner.patch(f"/api/tasks/{t['id']}", json={"private": True})
    assert r.status_code == 200 and r.json()["private"] is True, r.text
    assert powner.post(f"/api/tasks/{t['id']}/run").json()["status"] == "ok"
    second = powner.get("/api/tasks").json()[0]["conversation_id"]
    assert second != first
    with papp.state.db.session() as db:
        old, new = db.get(Conversation, first), db.get(Conversation, second)
        assert old is not None and not old.private  # the cloud chat was never made private
        assert new is not None and new.private and new.model == LOCAL_ID

    # Turning it off again needs no local model, and goes back to a cloud chat.
    r = powner.patch(f"/api/tasks/{t['id']}", json={"private": False})
    assert r.status_code == 200 and r.json()["private"] is False
    assert powner.post(f"/api/tasks/{t['id']}/run").json()["status"] == "ok"
    third = powner.get("/api/tasks").json()[0]["conversation_id"]
    with papp.state.db.session() as db:
        conv = db.get(Conversation, third)
        assert third not in (first, second) and conv is not None and not conv.private


def test_reviews_default_to_the_local_model(powner: TestClient) -> None:
    # With a local model set up, a new review is private.
    powner.put("/api/reviews/daily", json={"enabled": True, "time": "18:00"})
    assert powner.get("/api/reviews").json()["daily"]["private"] is True
    # It can be switched off, and a later save without `private` keeps the choice.
    r = powner.put("/api/reviews/daily", json={"enabled": True, "time": "18:00", "private": False})
    assert r.status_code == 200 and r.json()["daily"]["private"] is False
    r = powner.put("/api/reviews/daily", json={"enabled": True, "time": "19:00"})
    assert r.json()["daily"]["private"] is False
    r = powner.put("/api/reviews/daily", json={"enabled": True, "time": "19:00", "private": True})
    assert r.json()["daily"]["private"] is True


def test_without_a_local_model_reviews_use_the_cloud(owner: TestClient) -> None:
    owner.put("/api/reviews/weekly", json={"enabled": True, "time": "18:00", "day": "friday"})
    assert owner.get("/api/reviews").json()["weekly"]["private"] is False
    r = owner.put(
        "/api/reviews/weekly",
        json={"enabled": True, "time": "18:00", "day": "friday", "private": True},
    )
    assert r.status_code == 400 and "local model" in r.json()["detail"]


def test_a_cloud_review_never_lists_private_chats(powner: TestClient, papp: FastAPI) -> None:
    uid = _uid(papp)
    with papp.state.db.session() as db:
        db.add_all(
            [
                Conversation(user_id=uid, model="fake:echo", title="Planning the garden"),
                Conversation(user_id=uid, model=LOCAL_ID, title="Blood test results", private=True),
            ]
        )
        db.commit()
    now = datetime.now(UTC)
    with papp.state.db.session() as db:
        cloud = reviews.gather(db, uid, now - timedelta(days=1), now, "UTC")
        local = reviews.gather(db, uid, now - timedelta(days=1), now, "UTC", include_private=True)
    assert "Planning the garden" in cloud and "Blood test results" not in cloud
    assert "Chats active in this period: 1" in cloud
    assert "Planning the garden" in local and "Blood test results" in local

    # Through the real prompt: a cloud review leaves it out, a private one has it.
    powner.put("/api/reviews/daily", json={"enabled": True, "time": "18:00", "private": False})
    with papp.state.db.session() as db:
        t = db.query(ScheduledTask).filter_by(review="daily").one()
        assert "Blood test results" not in reviews.build_prompt(db, t, now)
        t.private = True
        assert "Blood test results" in reviews.build_prompt(db, t, now)


def test_a_private_review_runs_on_the_local_model(
    powner: TestClient, papp: FastAPI, local: LocalModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    powner.put("/api/reviews/daily", json={"enabled": True, "time": "18:00"})
    tid = powner.get("/api/tasks").json()[0]["id"]
    net = NetworkGuard(monkeypatch)
    cloud = CloudSpy(papp, monkeypatch)
    r = powner.post(f"/api/tasks/{tid}/run")
    assert r.status_code == 200 and r.json()["status"] == "ok", r.text
    powner.portal.call(papp.state.chat.wait_for_background)  # type: ignore[attr-defined]
    assert net.calls == [] and cloud.calls == []
    assert any("<facts>" in json.dumps(b) for b in local.bodies)
    # A review's prompt is still not editable as a task, Private included.
    r = powner.patch(f"/api/tasks/{tid}", json={"private": False})
    assert r.status_code == 400
