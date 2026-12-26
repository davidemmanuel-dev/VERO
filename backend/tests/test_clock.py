"""Vero knows the user's local time, so "tomorrow at 9" is a real time and not a guess."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.test_chat import fake, new_chat, send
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
