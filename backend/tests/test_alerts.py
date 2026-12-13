"""Audit log viewer and security alerts (Ops 5): new-device sign-in, repeated failed
sign-ins, unusual spend."""

from __future__ import annotations

from datetime import timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.conftest import BASE, OWNER, login, make_user, with_csrf
from vero.models import AuditLog, KnownDevice, UsageEvent, utcnow
from vero.services.alerts import device_label

CHROME_WIN = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36"
)
FIREFOX_LINUX = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"


def _login(app: FastAPI, ua: str, password: str = OWNER["password"]) -> int:
    with TestClient(app, base_url=BASE, headers={"user-agent": ua}) as c:
        with_csrf(c)
        r = c.post("/api/auth/login", json={"username": OWNER["username"], "password": password})
        return r.status_code


def _security_notes(owner: TestClient) -> list[dict[str, object]]:
    items = owner.get("/api/notifications").json()["items"]
    return [n for n in items if n["kind"] == "security"]


def _actions(app: FastAPI, action: str) -> list[AuditLog]:
    with app.state.db.session() as db:
        return list(db.scalars(select(AuditLog).where(AuditLog.action == action)))


def test_device_labels_come_from_a_fixed_list() -> None:
    assert device_label(CHROME_WIN) == "Chrome on Windows"
    assert device_label(FIREFOX_LINUX) == "Firefox on Linux"
    assert device_label("<script>alert(1)</script>") == "Unknown browser on unknown system"


def test_a_sign_in_from_a_new_device_alerts(app: FastAPI, owner: TestClient) -> None:
    assert _login(app, CHROME_WIN) == 200  # the first device: nothing to compare with
    assert _login(app, CHROME_WIN) == 200  # the same one again
    assert _security_notes(owner) == []
    assert _login(app, FIREFOX_LINUX) == 200
    notes = _security_notes(owner)
    assert len(notes) == 1 and notes[0]["title"] == "New sign-in: Firefox on Linux"
    assert "testclient" in str(notes[0]["body"])  # the IP the test client reports
    [a] = _actions(app, "alert.new_device")
    assert a.detail["device"] == "Firefox on Linux"
    with app.state.db.session() as db:
        devices = db.scalars(select(KnownDevice)).all()
        assert sorted(d.label for d in devices) == ["Chrome on Windows", "Firefox on Linux"]
        assert all("Mozilla" not in d.label for d in devices)  # never the raw header


def test_repeated_failed_sign_ins_alert_once(app: FastAPI, owner: TestClient) -> None:
    codes = [_login(app, CHROME_WIN, "wrong password!!") for _ in range(6)]
    assert codes[:5] == [401] * 5 and codes[5] == 429  # the rate limit stops the rest
    notes = _security_notes(owner)
    assert len(notes) == 1 and notes[0]["title"] == "5 failed sign-ins in 15 minutes"
    assert len(_actions(app, "alert.failed_logins")) == 1


def test_failed_sign_ins_for_unknown_names_alert_the_owner(app: FastAPI, owner: TestClient) -> None:
    for i in range(5):
        with TestClient(app, base_url=BASE) as c:
            with_csrf(c)
            c.post("/api/auth/login", json={"username": f"nobody{i}", "password": "x" * 12})
    notes = _security_notes(owner)
    assert len(notes) == 1 and "don't exist" in str(notes[0]["body"])


def _spend(app: FastAPI, cost: float, days_ago: int = 0) -> None:
    with app.state.db.session() as db:
        db.add(
            UsageEvent(
                feature="chat",
                model="fake:echo",
                status="done",
                cost_usd=cost,
                created_at=utcnow() - timedelta(days=days_ago),
            )
        )
        db.commit()


def test_unusual_spend_alerts_the_owner_once_a_day(app: FastAPI, owner: TestClient) -> None:
    for day in range(1, 15):
        _spend(app, 0.10, days_ago=day)  # a normal day: 10 cents
    meter = app.state.meter
    meter.record(scope=None, feature="chat", model="fake:echo", status="done", cost=0.25)
    assert _security_notes(owner) == []  # above average, but under the $1 floor
    meter.record(scope=None, feature="chat", model="fake:echo", status="done", cost=1.50)
    notes = _security_notes(owner)
    assert len(notes) == 1 and notes[0]["title"].startswith("Unusual spend today: $1.75")
    meter.record(scope=None, feature="chat", model="fake:echo", status="done", cost=2.00)
    assert len(_security_notes(owner)) == 1  # once a day
    [a] = _actions(app, "alert.unusual_spend")
    assert a.detail["average_usd"] == 0.1


def test_normal_spend_does_not_alert(app: FastAPI, owner: TestClient) -> None:
    for day in range(1, 15):
        _spend(app, 2.00, days_ago=day)
    app.state.meter.record(scope=None, feature="chat", model="fake:echo", status="done", cost=3.0)
    assert _security_notes(owner) == []


def test_audit_log_view(app: FastAPI, owner: TestClient) -> None:
    make_user(app, "member")
    m = login(app, "member")
    owner.put("/api/security/tool-policy/notes_create", json={"effect": "ask"})
    every = owner.get("/api/security/audit").json()
    actions = [e["action"] for e in every]
    assert "policy.changed" in actions and "auth.login" in actions
    assert {e["user"] for e in every} >= {"owner", "member"}
    # Newest first, and pages with ?before=.
    ids = [e["id"] for e in every]
    assert ids == sorted(ids, reverse=True)
    page = owner.get("/api/security/audit", params={"limit": 1, "before": ids[0]}).json()
    assert [e["id"] for e in page] == [ids[1]]
    # Groups.
    settings = owner.get("/api/security/audit", params={"group": "settings"}).json()
    assert [e["action"] for e in settings] == ["policy.changed"]
    signin = owner.get("/api/security/audit", params={"group": "signin"}).json()
    assert all(e["action"].startswith("auth.") for e in signin) and signin
    # A member sees only their own events.
    mine = m.get("/api/security/audit").json()
    assert mine and {e["user"] for e in mine} == {"member"}
