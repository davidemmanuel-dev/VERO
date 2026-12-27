"""Vero knows the user's local time, so "tomorrow at 9" is a real time and not a guess."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.test_chat import fake, new_chat, send
from vero.models import Todo, User
from vero.services.clock import find_zone, now_block

AT = datetime(2026, 12, 25, 23, 30, tzinfo=UTC)


def test_the_note_uses_the_users_own_day_and_offset() -> None:
    lagos = now_block(ZoneInfo("Africa/Lagos"), AT)
    assert "Saturday 26 December 2026, 00:30" in lagos  # already tomorrow there
    assert "Africa/Lagos, UTC+01:00" in lagos
    assert "UTC-03:30" in now_block(ZoneInfo("America/St_Johns"), AT)
    # Daylight saving is the zone's, not a fixed offset.
    assert "UTC+01:00" in now_block(ZoneInfo("Europe/London"), datetime(2026, 7, 1, tzinfo=UTC))
    assert "isn't known" in now_block(None, AT)


def test_bad_zone_names_are_ignored() -> None:
    for bad in (None, "", "Mars/Base", "../../etc/passwd", "/etc/passwd", "Africa"):
        assert find_zone(bad) is None


def post(client: TestClient, cid: str, **body: object) -> None:
    r = client.post(f"/api/chats/{cid}/messages", json={"content": "remind me at 9", **body})
    assert r.status_code == 200


def test_the_browsers_zone_reaches_the_model_but_not_the_chat(
    app: FastAPI, owner: TestClient
) -> None:
    cid = new_chat(owner)
    post(owner, cid, timezone="Africa/Lagos")
    first = fake(app).requests[-1]
    assert first.user_message.startswith("<now>") and "Africa/Lagos" in first.user_message
    assert first.user_message.endswith("remind me at 9")
    # Not in the system prompt (caching), nor in what is stored and replayed.
    assert "<now>" not in first.system_extra
    messages = owner.get(f"/api/chats/{cid}").json()["messages"]
    assert messages[0]["content"] == "remind me at 9"
    post(owner, cid, timezone="Africa/Lagos")
    assert "<now>" not in "".join(t.content for t in fake(app).requests[-1].history)
    # Trying again tells the time again.
    mid = messages[1]["id"]
    r = owner.post(f"/api/chats/{cid}/messages/{mid}/retry", json={"timezone": "Asia/Tokyo"})
    assert r.status_code == 200
    assert "Asia/Tokyo" in fake(app).requests[-1].user_message


def test_without_one_the_saved_zone_is_used_or_it_says_unknown(
    app: FastAPI, owner: TestClient
) -> None:
    cid = new_chat(owner)
    post(owner, cid, timezone="Not/AZone")
    assert "isn't known" in fake(app).requests[-1].user_message
    saved = owner.put("/api/notifications/settings", json={"timezone": "Africa/Lagos"})
    assert saved.status_code == 200
    send(owner, cid, "hello")
    assert "Africa/Lagos" in fake(app).requests[-1].user_message


async def test_a_reminder_keeps_its_moment_whatever_the_offset(app: FastAPI) -> None:
    """SQLite drops offsets: 09:00+01:00 used to come back as 09:00 UTC, an hour late."""
    with app.state.db.session() as db:
        user = User(username="lagos", password_hash="x", role="user")
        db.add(user)
        db.commit()
        at = datetime.fromisoformat("2026-12-27T09:00:00+01:00")
        db.add(Todo(user_id=user.id, title="Call Ada", remind_at=at))
        db.commit()
    with app.state.db.session() as db:
        saved = db.scalars(select(Todo)).one()
        assert saved.remind_at is not None
        assert saved.remind_at.replace(tzinfo=UTC) == at
        # Compared as a moment too: due at 08:00 UTC, not 09:00.
        due = datetime(2026, 12, 27, 8, 1, tzinfo=UTC)
        assert db.scalar(select(Todo.id).where(Todo.remind_at <= due)) == saved.id


def test_saved_times_say_they_are_utc(owner: TestClient) -> None:
    """Without an offset the browser reads a time as local: in Lagos, an hour early."""
    cid = new_chat(owner)
    before = datetime.now(UTC)
    post(owner, cid)
    chat = owner.get(f"/api/chats/{cid}").json()
    listed = next(c for c in owner.get("/api/chats").json() if c["id"] == cid)
    times = [m["created_at"] for m in chat["messages"]] + [listed["updated_at"]]
    assert len(times) == 3
    for at in map(datetime.fromisoformat, times):
        assert at.utcoffset() == timedelta(0)
        assert abs(at - before) < timedelta(minutes=1)
