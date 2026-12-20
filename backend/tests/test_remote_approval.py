"""Remote approval: a phone call can approve or deny one waiting tool call, but only when
Twilio signed every callback, the PIN (stored hashed) is right, the session hasn't
expired, and the action is exactly the one the call was placed for."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from twilio.request_validator import RequestValidator

from tests.conftest import BASE, OWNER, SETUP_TOKEN
from vero.agent.approvals import Pending
from vero.config import Settings
from vero.models import (
    AuditLog,
    Conversation,
    Notification,
    NotifySettings,
    RemoteApprovalSession,
    RemoteApprovalSettings,
    User,
)
from vero.notify.calls import Caller
from vero.security.passwords import hash_password
from vero.security.sessions import create_session
from vero.services import remote_approval as ra

ACCOUNT = "AC" + "1" * 32
TOKEN = "t" * 32
FROM = "+15550001111"
PHONE = "+2348012345678"
PUBLIC = "https://vero.example.com"
PIN = "493817"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        public_origin=BASE,
        cookie_secure=True,
        setup_token=SETUP_TOKEN,  # type: ignore[arg-type]
        enable_fake_provider=True,
        default_model="fake:echo",
        anthropic_api_key=None,
        enable_scheduler=False,
        twilio_account_sid=ACCOUNT,
        twilio_auth_token=SecretStr(TOKEN),
        twilio_from=FROM,
        remote_approval_public_url=PUBLIC + "/",
    )


class Phone:
    """Twilio's Calls API: records each call Vero asks for."""

    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []

    def handler(self, req: httpx.Request) -> httpx.Response:
        assert req.url.host == "api.twilio.com" and req.method == "POST"
        form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        self.calls.append(form)
        return httpx.Response(201, json={"sid": f"CA{len(self.calls):032x}"})


@pytest.fixture
def phone(app: FastAPI, settings: Settings) -> Phone:
    p = Phone()
    app.state.notify.caller = Caller(settings, httpx.MockTransport(p.handler))
    return p


def sign(url: str, form: dict[str, str], token: str = TOKEN) -> str:
    return str(RequestValidator(token).compute_signature(url, form))


class Env:
    def __init__(self, app: FastAPI, client: httpx.AsyncClient, uid: str, cid: str) -> None:
        self.app, self.client, self.uid, self.cid = app, client, uid, cid

    @property
    def service(self) -> ra.RemoteApprovalService:
        s: ra.RemoteApprovalService = self.app.state.remote_approval
        return s

    def pending(self, tool: str = "notes_create", args: dict[str, Any] | None = None) -> Pending:
        return self.app.state.chat.broker.create(
            self.uid, self.cid, tool, args or {"title": "Groceries"}, risk="write"
        )

    async def call(self, p: Pending) -> str:
        r = await self.client.post(f"/api/chats/{self.cid}/approvals/{p.id}/call")
        assert r.status_code == 202, r.text
        return str(r.json()["session"])

    def call_sid(self, sid: str) -> str:
        with self.app.state.db.session() as db:
            sess = db.get(RemoteApprovalSession, sid)
            assert sess is not None and sess.call_sid
            return sess.call_sid

    def form(self, sid: str, **extra: str) -> dict[str, str]:
        return {"CallSid": self.call_sid(sid), "AccountSid": ACCOUNT, "From": FROM, "To": PHONE,
                **extra}  # fmt: skip

    async def twilio(
        self,
        path: str,
        sid: str,
        form: dict[str, str] | None = None,
        *,
        signature: str | None = None,
    ) -> httpx.Response:
        form = self.form(sid) if form is None else form
        url = f"{PUBLIC}{path}?{urlencode({'s': sid})}"
        sig = sign(url, form) if signature is None else signature
        # No session cookie and no CSRF token: Twilio has neither.
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url=BASE
        ) as bare:
            return await bare.post(
                f"{path}?{urlencode({'s': sid})}",
                content=urlencode(form),
                headers={"x-twilio-signature": sig,
                         "content-type": "application/x-www-form-urlencoded"},
            )  # fmt: skip

    def session(self, sid: str) -> RemoteApprovalSession:
        with self.app.state.db.session() as db:
            sess = db.get(RemoteApprovalSession, sid)
            assert sess is not None
            db.expunge(sess)
            return sess


@pytest.fixture
async def env(app: FastAPI, phone: Phone) -> AsyncIterator[Env]:
    with app.state.db.session() as db:
        user = User(username="ada", password_hash=hash_password(OWNER["password"]), role="owner")
        db.add(user)
        db.flush()
        conv = Conversation(user_id=user.id, model="fake:echo")
        db.add(conv)
        db.add(NotifySettings(user_id=user.id, phone=PHONE, phone_verified=True))
        db.add(RemoteApprovalSettings(user_id=user.id, pin_hash=hash_password(PIN), enabled=True))
        db.commit()
        token = create_session(db, user, 1)
        db.commit()
        uid, cid = user.id, conv.id
    csrf = secrets.token_urlsafe(16)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=BASE,
        cookies={"vero_session": token, "vero_csrf": csrf},
        headers={"x-csrf-token": csrf},
    ) as client:
        yield Env(app, client, uid, cid)


# -- the call -------------------------------------------------------------------------------
async def test_pin_then_approve_resolves_exactly_that_approval(env: Env, phone: Phone) -> None:
    p = env.pending()
    sid = await env.call(p)
    placed = phone.calls[-1]
    assert placed["To"] == PHONE and placed["From"] == FROM
    assert placed["Url"] == f"{PUBLIC}{ra.VOICE_PATH}?s={sid}"
    assert placed["StatusCallback"] == f"{PUBLIC}{ra.STATUS_PATH}?s={sid}"
    assert "Twiml" not in placed

    r = await env.twilio(ra.VOICE_PATH, sid)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
    assert "Enter your Vero PIN" in r.text and f"{ra.PIN_PATH}?s={sid}" in r.text
    assert "notes" not in r.text  # nothing about the action before the PIN

    r = await env.twilio(ra.PIN_PATH, sid, env.form(sid, Digits=PIN))
    assert "Vero wants to use notes create" in r.text and "Groceries" not in r.text
    assert env.session(sid).status == "verified"

    r = await env.twilio(ra.DECIDE_PATH, sid, env.form(sid, Digits="1"))
    assert "Approved" in r.text
    assert await asyncio.wait_for(p.future, 1) == "allow"
    assert env.session(sid).status == "approved"

    # The session is used up: replaying the decision decides nothing more.
    r = await env.twilio(ra.DECIDE_PATH, sid, env.form(sid, Digits="2"))
    assert "Approved" not in r.text and "Denied" not in r.text
    with env.app.state.db.session() as db:
        detail = [a.detail for a in db.scalars(select(AuditLog).where(
            AuditLog.action == "tool.approved"))]  # fmt: skip
        assert detail and detail[0]["via"] == "phone"


async def test_deny_with_2(env: Env) -> None:
    p = env.pending()
    sid = await env.call(p)
    await env.twilio(ra.PIN_PATH, sid, env.form(sid, Digits=PIN))
    r = await env.twilio(ra.DECIDE_PATH, sid, env.form(sid, Digits="2"))
    assert "Denied" in r.text
    assert await asyncio.wait_for(p.future, 1) == "deny"


async def test_decide_needs_the_pin_first(env: Env) -> None:
    p = env.pending()
    sid = await env.call(p)
    r = await env.twilio(ra.DECIDE_PATH, sid, env.form(sid, Digits="1"))
    assert "Approved" not in r.text
    assert not p.future.done()


# -- Twilio's signature and the call's identity ---------------------------------------------
async def test_unsigned_or_forged_callbacks_are_refused(env: Env) -> None:
    p = env.pending()
    sid = await env.call(p)
    form = env.form(sid, Digits=PIN)
    assert (await env.twilio(ra.PIN_PATH, sid, form, signature="")).status_code == 403
    assert (await env.twilio(ra.PIN_PATH, sid, form, signature="AAAA")).status_code == 403
    # Signed with another account's token.
    url = f"{PUBLIC}{ra.PIN_PATH}?s={sid}"
    bad = sign(url, form, token="x" * 32)
    assert (await env.twilio(ra.PIN_PATH, sid, form, signature=bad)).status_code == 403
    # A valid signature for different fields (Digits changed after signing).
    good_for_other = sign(url, {**form, "Digits": "000000"})
    assert (await env.twilio(ra.PIN_PATH, sid, form, signature=good_for_other)).status_code == 403
    # Signed for another session's URL.
    other = sign(f"{PUBLIC}{ra.PIN_PATH}?s={'0' * 32}", form)
    assert (await env.twilio(ra.PIN_PATH, sid, form, signature=other)).status_code == 403
    assert env.session(sid).attempts == 0 and env.session(sid).status == "pending"


@pytest.mark.parametrize(
    "field,value",
    [
        ("CallSid", "CA" + "f" * 32),
        ("AccountSid", "AC" + "2" * 32),
        ("From", "+15559999999"),
        ("To", "+15551234567"),
    ],
)
async def test_signed_but_wrong_call_is_refused(env: Env, field: str, value: str) -> None:
    p = env.pending()
    sid = await env.call(p)
    r = await env.twilio(ra.PIN_PATH, sid, {**env.form(sid, Digits=PIN), field: value})
    assert r.status_code == 403
    assert env.session(sid).status == "pending"


async def test_extra_query_or_repeated_fields_are_refused(env: Env) -> None:
    p = env.pending()
    sid = await env.call(p)
    form = env.form(sid)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=env.app), base_url=BASE) as c:
        url = f"{ra.VOICE_PATH}?s={sid}&x=1"
        r = await c.post(url, content=urlencode(form), headers={
            "x-twilio-signature": sign(PUBLIC + url, form)})  # fmt: skip
        assert r.status_code == 403
        body = urlencode(form) + "&Digits=1&Digits=2"
        r = await c.post(f"{ra.DECIDE_PATH}?s={sid}", content=body,
                         headers={"x-twilio-signature": "x"})  # fmt: skip
        assert r.status_code == 403


async def test_first_callback_binds_the_call_sid(env: Env, phone: Phone, app: FastAPI) -> None:
    """Twilio may fetch the first page before Vero stored the SID; it's bound then, and a
    second call SID can't use the session afterwards."""
    p = env.pending()
    sid = await env.call(p)
    with app.state.db.session() as db:
        sess = db.get(RemoteApprovalSession, sid)
        assert sess is not None
        sess.call_sid = None
        db.commit()
    first = "CA" + "a" * 32
    form = {"CallSid": first, "AccountSid": ACCOUNT, "From": FROM, "To": PHONE}
    assert (await env.twilio(ra.VOICE_PATH, sid, form)).status_code == 200
    assert env.session(sid).call_sid == first
    other = {**form, "CallSid": "CA" + "b" * 32}
    assert (await env.twilio(ra.VOICE_PATH, sid, other)).status_code == 403


# -- PIN tries and lockout ------------------------------------------------------------------
async def test_three_wrong_pins_end_the_call(env: Env) -> None:
    p = env.pending()
    sid = await env.call(p)
    for i in range(3):
        r = await env.twilio(ra.PIN_PATH, sid, env.form(sid, Digits="111222"))
        assert ("<Gather" in r.text) == (i < 2)
    assert env.session(sid).status == "failed"
    # Even the right PIN can't reopen it.
    r = await env.twilio(ra.PIN_PATH, sid, env.form(sid, Digits=PIN))
    assert "Vero wants" not in r.text and not p.future.done()


async def test_five_wrong_pins_across_calls_lock_it(env: Env, app: FastAPI) -> None:
    sids = []
    for _ in range(2):
        p = env.pending()
        sid = await env.call(p)
        sids.append(sid)
        for _ in range(3):
            r = await env.twilio(ra.PIN_PATH, sid, env.form(sid, Digits="111222"))
            if "locked" in r.text:
                break
    assert "locked" in r.text
    with app.state.db.session() as db:
        s = db.get(RemoteApprovalSettings, env.uid)
        assert s is not None and s.locked_until is not None
        assert s.locked_until.replace(tzinfo=UTC) > datetime.now(UTC) + timedelta(minutes=29)
        assert db.scalar(select(Notification).where(Notification.title == "Remote approval locked"))
    # Locked: no new calls, and the status says until when.
    p = env.pending()
    r = await env.client.post(f"/api/chats/{env.cid}/approvals/{p.id}/call")
    assert r.status_code == 400
    assert (await env.client.get("/api/remote-approval")).json()["locked_until"]


async def test_right_pin_resets_the_count(env: Env, app: FastAPI) -> None:
    p = env.pending()
    sid = await env.call(p)
    await env.twilio(ra.PIN_PATH, sid, env.form(sid, Digits="111222"))
    await env.twilio(ra.PIN_PATH, sid, env.form(sid, Digits=PIN))
    with app.state.db.session() as db:
        s = db.get(RemoteApprovalSettings, env.uid)
        assert s is not None and s.failed_attempts == 0


# -- binding and expiry ---------------------------------------------------------------------
async def test_changed_action_decides_nothing(env: Env) -> None:
    p = env.pending(args={"title": "Groceries"})
    sid = await env.call(p)
    await env.twilio(ra.PIN_PATH, sid, env.form(sid, Digits=PIN))
    p.args["title"] = "Something else"
    r = await env.twilio(ra.DECIDE_PATH, sid, env.form(sid, Digits="1"))
    assert "changed" in r.text and not p.future.done()
    assert env.session(sid).status == "failed"


async def test_expired_session_decides_nothing(env: Env, app: FastAPI) -> None:
    p = env.pending()
    sid = await env.call(p)
    await env.twilio(ra.PIN_PATH, sid, env.form(sid, Digits=PIN))
    with app.state.db.session() as db:
        sess = db.get(RemoteApprovalSession, sid)
        assert sess is not None
        sess.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    r = await env.twilio(ra.DECIDE_PATH, sid, env.form(sid, Digits="1"))
    assert "no longer waiting" in r.text and not p.future.done()
    assert env.session(sid).status == "expired"


async def test_session_never_outlives_the_approval(env: Env, settings: Settings) -> None:
    p = env.pending()
    sid = await env.call(p)
    left = env.session(sid).expires_at.replace(tzinfo=UTC) - datetime.now(UTC)
    assert left <= timedelta(seconds=min(ra.SESSION_SECONDS, settings.approval_timeout_seconds))


async def test_decided_in_vero_first(env: Env) -> None:
    p = env.pending()
    sid = await env.call(p)
    await env.twilio(ra.PIN_PATH, sid, env.form(sid, Digits=PIN))
    assert env.app.state.chat.broker.resolve(env.uid, env.cid, p.id, "deny")
    await asyncio.wait_for(asyncio.shield(p.future), 1)
    r = await env.twilio(ra.DECIDE_PATH, sid, env.form(sid, Digits="1"))
    assert "Approved" not in r.text
    assert p.future.result() == "deny"


async def test_one_call_per_approval_and_only_own_chat(env: Env, app: FastAPI) -> None:
    p = env.pending()
    await env.call(p)
    r = await env.client.post(f"/api/chats/{env.cid}/approvals/{p.id}/call")
    assert r.status_code == 400
    r = await env.client.post(f"/api/chats/{'0' * 32}/approvals/{p.id}/call")
    assert r.status_code == 404
    r = await env.client.post(f"/api/chats/{env.cid}/approvals/{'f' * 32}/call")
    assert r.status_code == 400


async def test_status_callback_closes_the_session(env: Env) -> None:
    p = env.pending()
    sid = await env.call(p)
    r = await env.twilio(ra.STATUS_PATH, sid, env.form(sid, CallStatus="completed"))
    assert r.status_code == 204
    assert env.session(sid).status == "ended"
    r = await env.twilio(ra.PIN_PATH, sid, env.form(sid, Digits=PIN))
    assert "Vero wants" not in r.text


async def test_rings_after_the_grace_period_only_if_still_waiting(env: Env, phone: Phone) -> None:
    env.service.grace_seconds = 0.05
    answered = env.pending()
    env.app.state.chat.broker.resolve(env.uid, env.cid, answered.id, "allow")
    waiting = env.pending()
    for _ in range(100):
        if phone.calls:
            break
        await asyncio.sleep(0.02)
    await asyncio.sleep(0.1)
    assert len(phone.calls) == 1
    with env.app.state.db.session() as db:
        sess = db.scalar(select(RemoteApprovalSession))
        assert sess is not None and sess.approval_id == waiting.id


async def test_no_ring_when_turned_off(env: Env, phone: Phone, app: FastAPI) -> None:
    env.service.grace_seconds = 0.01
    with app.state.db.session() as db:
        s = db.get(RemoteApprovalSettings, env.uid)
        assert s is not None
        s.enabled = False
        db.commit()
    env.pending()
    await asyncio.sleep(0.1)
    assert phone.calls == []


# -- settings -------------------------------------------------------------------------------
@pytest.fixture
def owner_client(client: TestClient) -> TestClient:
    from tests.conftest import with_csrf

    r = client.post("/api/auth/setup", json={**OWNER, "setup_token": SETUP_TOKEN})
    assert r.status_code == 201
    return with_csrf(client)


def test_settings_flow(owner_client: TestClient, app: FastAPI) -> None:
    c = owner_client
    st = c.get("/api/remote-approval").json()
    assert st["available"] and not st["enabled"] and not st["pin_set"]
    assert c.put("/api/remote-approval", json={"enabled": True}).status_code == 400  # no PIN

    pw = OWNER["password"]
    r = c.put("/api/remote-approval/pin", json={"pin": PIN, "password": "wrong password!"})
    assert r.status_code == 403
    for weak in ("111111", "123456", "987654", "12345", "abcdef12", "1" * 13):
        r = c.put("/api/remote-approval/pin", json={"pin": weak, "password": pw})
        assert r.status_code in (400, 422), weak
    assert c.put("/api/remote-approval/pin", json={"pin": PIN, "password": pw}).status_code == 204
    with app.state.db.session() as db:
        s = db.scalar(select(RemoteApprovalSettings))
        assert s is not None and s.pin_hash and s.pin_hash.startswith("$argon2id$")
        assert PIN not in s.pin_hash

    # The phone number must be confirmed first.
    r = c.put("/api/remote-approval", json={"enabled": True})
    assert r.status_code == 400 and "phone" in r.json()["detail"]
    with app.state.db.session() as db:
        uid = db.scalar(select(User.id))
        db.add(NotifySettings(user_id=uid, phone=PHONE, phone_verified=True))
        db.commit()
    assert c.put("/api/remote-approval", json={"enabled": True}).status_code == 204
    assert c.get("/api/remote-approval").json()["enabled"]

    assert c.delete("/api/remote-approval/pin").status_code == 204
    st = c.get("/api/remote-approval").json()
    assert not st["enabled"] and not st["pin_set"]


def test_settings_need_csrf_but_callbacks_dont(app: FastAPI, owner_client: TestClient) -> None:
    bare = TestClient(app, base_url=BASE)
    bare.cookies.update(owner_client.cookies)
    r = bare.put("/api/remote-approval", json={"enabled": False})
    assert r.status_code == 403 and "CSRF" in r.text
    # Callbacks reach the signature check (403 without detail), not the CSRF check.
    r = bare.post(f"{ra.VOICE_PATH}?s={'0' * 32}", content="CallSid=x")
    assert r.status_code == 403 and "CSRF" not in r.text


def test_unavailable_without_public_url(tmp_path: Path) -> None:
    from vero.main import create_app

    s = Settings(data_dir=tmp_path / "d", public_origin=BASE, setup_token=SETUP_TOKEN,  # type: ignore[arg-type]
                 enable_fake_provider=True, default_model="fake:echo",
                 twilio_account_sid=ACCOUNT, twilio_auth_token=SecretStr(TOKEN),
                 twilio_from=FROM)  # fmt: skip
    app = create_app(s)
    assert not app.state.remote_approval.available
    assert not app.state.remote_approval.signature_ok(ra.VOICE_PATH, "0" * 32, {}, "sig")


def test_pin_rules_and_tool_words() -> None:
    assert ra.check_pin(" 493817 ") == "493817"
    for bad in ("", "12345", "1234567890123", "000000", "234567", "765432", "12a456"):
        with pytest.raises(ra.RemoteApprovalError):
            ra.check_pin(bad)
    assert ra.tool_words("mcp__files__write_file") == "files write file"
    assert ra.tool_words("<Say>press 1</Say>") == "Say press 1 Say"
    assert ra.tool_words("!!!") == "a tool"


def test_action_hash_covers_every_part() -> None:
    base = ("u", "c", "a", "t", {"x": 1})
    h = ra.action_hash(*base)
    assert h == ra.action_hash("u", "c", "a", "t", {"x": 1})
    for i, other in enumerate(["U", "C", "A", "T", {"x": 2}]):
        changed = list(base)
        changed[i] = other
        assert ra.action_hash(*changed) != h  # type: ignore[arg-type]
