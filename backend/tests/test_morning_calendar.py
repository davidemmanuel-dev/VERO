"""The morning check-in reads today's Google Calendar (read-only), and does without it."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests import test_google
from tests.test_google import FakeGoogle, connect

# Google's fake endpoints and the client settings they need.
settings, fake = test_google.settings, test_google.fake


def _morning(owner: TestClient) -> str:
    owner.put("/api/reviews/morning", json={"enabled": True, "time": "07:00", "timezone": "UTC"})
    tid = next(t["id"] for t in owner.get("/api/tasks").json() if t["review"] == "morning")
    r = owner.post(f"/api/tasks/{tid}/run")
    assert r.status_code == 200 and r.json()["status"] == "ok", r.text
    return str(r.json()["output"])  # fake:echo repeats the prompt


def test_morning_check_in_lists_todays_calendar(
    app: FastAPI, owner: TestClient, fake: FakeGoogle
) -> None:
    assert connect(owner, fake, ["calendar"]).status_code in (302, 303, 307)
    out = _morning(owner)
    assert "Calendar events today: 1\n- 10:00-11:00: Dentist" in out
    reads = [r for r in fake.requests if r.url.path.endswith("/events")]
    assert reads and all(r.method == "GET" for r in reads)  # only read
    params: dict[str, Any] = dict(reads[-1].url.params)
    assert params["singleEvents"] == "true" and params["timeMin"].endswith("00:00:00+00:00")


def test_morning_check_in_without_a_calendar(owner: TestClient, fake: FakeGoogle) -> None:
    out = _morning(owner)
    assert "Calendar events today" not in out and "Reminders due today" in out
    assert not [r for r in fake.requests if r.url.path.endswith("/events")]
