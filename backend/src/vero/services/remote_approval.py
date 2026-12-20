"""Remote approval: approve or deny a paused tool call from a phone call.

When a tool call waits for approval and nobody has answered it in Vero for a short while,
Vero can phone the user's confirmed number. The call asks for their PIN; only after the PIN
is right does it say which tool is waiting, and only then does a key press approve or deny
it. The rules that keep this safe:

- **Only Twilio can drive a call.** Every callback must carry a valid X-Twilio-Signature
  (HMAC-SHA1 with the auth token over the exact callback URL Vero gave Twilio plus the
  form fields), come for this Twilio account, from Vero's number to the user's confirmed
  number, and name the call SID bound to the session. Anything else gets a 403 and changes
  nothing. The callback paths are exempt from CSRF (Twilio has no cookie) and from nothing
  else.
- **The PIN is never stored.** It is hashed with argon2id like a password. Three wrong
  PINs end the call; five in a row, across calls, lock remote approval for 30 minutes
  and tell the user in Vero. A right PIN resets the count.
- **One session, one action.** A session is bound to one pending approval: its id, chat,
  user, and a SHA-256 of the exact tool name and arguments. Before the decision is
  applied, the hash is computed again from the approval that is still waiting, and a
  mismatch (or an approval that is gone or already decided) decides nothing.
- **Sessions expire.** Five minutes at most, never past the approval's own timeout. A
  session is used once: after a decision, or a hang-up, it is closed.
- **Nothing from the model is read out.** The call says Vero's own words and the tool's
  name (letters and digits only), never the arguments, which could carry text written to
  talk the listener into pressing 1. The details stay in Vero.

The approval itself still lives in this process's ApprovalBroker, so remote approval works
with the single API process Vero runs as.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import itertools
import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from xml.sax.saxutils import escape, quoteattr

from sqlalchemy import select
from sqlalchemy.orm import Session
from twilio.request_validator import RequestValidator

from vero.agent.approvals import ApprovalBroker, Decision, Pending
from vero.config import Settings
from vero.db import Database
from vero.models import NotifySettings, RemoteApprovalSession, RemoteApprovalSettings
from vero.notify.calls import Caller, CallError
from vero.security.passwords import hash_password, verify_password
from vero.services.audit import audit

log = logging.getLogger("vero.remote_approval")

PREFIX = "/api/remote-approval/twilio"
VOICE_PATH = f"{PREFIX}/voice"
PIN_PATH = f"{PREFIX}/pin"
DECIDE_PATH = f"{PREFIX}/decide"
STATUS_PATH = f"{PREFIX}/status"
CALLBACK_PATHS = frozenset({VOICE_PATH, PIN_PATH, DECIDE_PATH, STATUS_PATH})

PIN_MIN, PIN_MAX = 6, 12
PIN_RE = re.compile(rf"^\d{{{PIN_MIN},{PIN_MAX}}}$")
TRIES_PER_CALL = 3
FAILS_BEFORE_LOCK = 5
LOCK_MINUTES = 30
SESSION_SECONDS = 300
# How long an approval waits in Vero before the phone rings (capped by the timeout).
GRACE_SECONDS = 60
MIN_SESSION_SECONDS = 30
SID_RE = re.compile(r"^CA[0-9a-fA-F]{32}$")
SESSION_ID_RE = re.compile(r"^[0-9a-f]{32}$")

# pending: call placed, waiting for the PIN; verified: PIN right, waiting for 1 or 2.
OPEN = ("pending", "verified")


class RemoteApprovalError(Exception):
    """Shown to the user."""


def now_utc() -> datetime:
    return datetime.now(UTC)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def action_hash(
    user_id: str, conversation_id: str, approval_id: str, tool: str, args: dict[str, Any]
) -> str:
    """SHA-256 over the exact action: who, where, which approval, which tool, which input."""
    canon = json.dumps(
        {"u": user_id, "c": conversation_id, "a": approval_id, "t": tool, "i": args},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canon.encode()).hexdigest()


def pending_hash(p: Pending) -> str:
    return action_hash(p.user_id, p.conversation_id, p.id, p.tool, p.args)


def check_pin(pin: str) -> str:
    """A PIN is 6 to 12 digits, not one digit repeated and not a straight run."""
    pin = (pin or "").strip()
    if not PIN_RE.fullmatch(pin):
        raise RemoteApprovalError(f"Use {PIN_MIN} to {PIN_MAX} digits")
    digits = [int(c) for c in pin]
    steps = {b - a for a, b in itertools.pairwise(digits)}
    if len(set(digits)) == 1 or steps in ({1}, {-1}):
        raise RemoteApprovalError("That PIN is too easy to guess")
    return pin


def tool_words(tool: str) -> str:
    """'mcp__files__write_file' -> 'files write file'. Letters and digits only."""
    words = re.sub(r"[^A-Za-z0-9]+", " ", tool.removeprefix("mcp__")).strip()
    return " ".join(words.split()[:8])[:80] or "a tool"


def say(*lines: str) -> str:
    return "".join(f"<Say>{escape(line)}</Say>" for line in lines)


def response(body: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>'


def hangup(*lines: str) -> str:
    return response(say(*lines) + "<Hangup/>")


class RemoteApprovalService:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        broker: ApprovalBroker,
        caller: Caller | None = None,
        notify: Any = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.broker = broker
        self._caller = caller
        self.notify = notify  # NotifyService: its caller, and "remote approval is locked"
        self._tasks: set[asyncio.Task[None]] = set()
        self.grace_seconds: float = GRACE_SECONDS

    # -- configuration ----------------------------------------------------------------------
    @property
    def caller(self) -> Caller:
        """The same Twilio caller urgent calls use (one configuration, one number)."""
        if self._caller is not None:
            return self._caller
        caller: Caller = self.notify.caller
        return caller

    @property
    def available(self) -> bool:
        s = self.settings
        return bool(self.caller.available and s.twilio_auth_token and s.remote_approval_public_url)

    def url(self, path: str, session_id: str) -> str:
        base = self.settings.remote_approval_public_url or ""
        return f"{base}{path}?{urlencode({'s': session_id})}"

    def prefs(self, db: Session, user_id: str) -> RemoteApprovalSettings:
        s = db.get(RemoteApprovalSettings, user_id)
        if s is None:
            s = RemoteApprovalSettings(user_id=user_id, enabled=False, failed_attempts=0)
            db.add(s)
            db.flush()
        return s

    @staticmethod
    def phone(db: Session, user_id: str) -> str | None:
        n = db.get(NotifySettings, user_id)
        return n.phone if n is not None and n.phone and n.phone_verified else None

    @staticmethod
    def locked(s: RemoteApprovalSettings, now: datetime | None = None) -> bool:
        return s.locked_until is not None and _aware(s.locked_until) > (now or now_utc())

    def status(self, db: Session, user_id: str) -> dict[str, Any]:
        s = self.prefs(db, user_id)
        locked = self.locked(s)
        return {
            "available": self.available,
            "enabled": bool(s.enabled),
            "pin_set": s.pin_hash is not None,
            "phone_verified": self.phone(db, user_id) is not None,
            "locked_until": (
                _aware(s.locked_until).isoformat() if locked and s.locked_until else None
            ),
            "pin_min": PIN_MIN,
            "pin_max": PIN_MAX,
        }

    def set_pin(self, db: Session, user_id: str, pin: str) -> None:
        s = self.prefs(db, user_id)
        s.pin_hash = hash_password(check_pin(pin))
        s.failed_attempts, s.locked_until = 0, None
        self._close_open(db, user_id, "ended")  # a call in progress used the old PIN

    def clear(self, db: Session, user_id: str) -> None:
        s = self.prefs(db, user_id)
        s.pin_hash, s.enabled = None, False
        s.failed_attempts, s.locked_until = 0, None
        self._close_open(db, user_id, "ended")

    def set_enabled(self, db: Session, user_id: str, enabled: bool) -> None:
        s = self.prefs(db, user_id)
        if enabled:
            if not self.available:
                raise RemoteApprovalError("Remote approval isn't set up on this server")
            if s.pin_hash is None:
                raise RemoteApprovalError("Set a PIN first")
            if self.phone(db, user_id) is None:
                raise RemoteApprovalError("Confirm your phone number under Notifications first")
        s.enabled = enabled
        if not enabled:
            self._close_open(db, user_id, "ended")

    def ready(self, db: Session, user_id: str) -> bool:
        s = db.get(RemoteApprovalSettings, user_id)
        return bool(
            self.available
            and s is not None
            and s.enabled
            and s.pin_hash
            and not self.locked(s)
            and self.phone(db, user_id)
        )

    def _close_open(self, db: Session, user_id: str, status: str) -> None:
        for sess in db.scalars(
            select(RemoteApprovalSession).where(
                RemoteApprovalSession.user_id == user_id,
                RemoteApprovalSession.status.in_(OPEN),
            )
        ):
            sess.status, sess.completed_at = status, now_utc()

    # -- placing the call -------------------------------------------------------------------
    def on_pending(self, p: Pending) -> None:
        """Broker listener: ring after the grace period if the approval still waits."""
        if not self.available:
            return
        task = asyncio.get_running_loop().create_task(self._after_grace(p))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _remaining(self, p: Pending) -> float:
        return self.settings.approval_timeout_seconds - (time.monotonic() - p.created)

    async def _after_grace(self, p: Pending) -> None:
        delay = min(self.grace_seconds, self._remaining(p) / 3)
        try:
            await asyncio.wait_for(asyncio.shield(p.future), timeout=max(delay, 0))
            return  # decided (or discarded) in time: no call
        except TimeoutError:
            pass
        with self.db.session() as db:
            if not self.ready(db, p.user_id):
                return
        try:
            await self.start_call(p.user_id, p.conversation_id, p.id)
        except RemoteApprovalError as exc:
            log.info("remote approval call not placed: %s", exc)

    async def start_call(self, user_id: str, conversation_id: str, approval_id: str) -> str:
        """Opens a session bound to this exact pending approval and rings the user."""
        p = self.broker.get(user_id, conversation_id, approval_id)
        if p is None or p.future.done():
            raise RemoteApprovalError("That approval is no longer waiting")
        remaining = self._remaining(p)
        if remaining < MIN_SESSION_SECONDS:
            raise RemoteApprovalError("That approval is about to expire")
        with self.db.session() as db:
            if not self.ready(db, user_id):
                raise RemoteApprovalError("Remote approval isn't turned on")
            existing = db.scalar(
                select(RemoteApprovalSession).where(
                    RemoteApprovalSession.approval_id == approval_id
                )
            )
            if existing is not None:
                raise RemoteApprovalError("Vero already called about this approval")
            number = self.phone(db, user_id)
            sess = RemoteApprovalSession(
                user_id=user_id,
                conversation_id=conversation_id,
                approval_id=approval_id,
                action_hash=pending_hash(p),
                status="pending",
                attempts=0,
                expires_at=now_utc() + timedelta(seconds=min(SESSION_SECONDS, remaining)),
            )
            db.add(sess)
            audit(db, user_id, "remote_approval.call", approval=approval_id, tool=p.tool)
            db.commit()
            sid = sess.id
        try:
            call_sid = await self.caller.call_url(
                number or "", self.url(VOICE_PATH, sid), self.url(STATUS_PATH, sid)
            )
        except CallError as exc:
            self._finish(sid, "failed")
            raise RemoteApprovalError(str(exc)) from None
        if call_sid:
            with self.db.session() as db:
                placed = db.get(RemoteApprovalSession, sid)
                if placed is not None and placed.call_sid is None:
                    placed.call_sid = call_sid
                    db.commit()
                elif placed is not None and placed.call_sid != call_sid:
                    placed.status, placed.completed_at = "failed", now_utc()
                    db.commit()
        return sid

    def _finish(self, sid: str, status: str) -> None:
        with self.db.session() as db:
            sess = db.get(RemoteApprovalSession, sid)
            if sess is not None and sess.status in OPEN:
                sess.status, sess.completed_at = status, now_utc()
                db.commit()

    # -- callbacks --------------------------------------------------------------------------
    def signature_ok(self, path: str, session_id: str, form: dict[str, str], sig: str) -> bool:
        """The URL is rebuilt from the configured base, never from the request's Host."""
        token = self.settings.twilio_auth_token
        if not self.available or token is None or not sig:
            return False
        validator = RequestValidator(token.get_secret_value())
        return bool(validator.validate(self.url(path, session_id), form, sig))

    def session_for(
        self, db: Session, session_id: str, form: dict[str, str]
    ) -> RemoteApprovalSession | None:
        """The open session this call belongs to, or None. Binds the call SID on first use."""
        if not SESSION_ID_RE.fullmatch(session_id):
            return None
        sess = db.get(RemoteApprovalSession, session_id)
        if sess is None:
            return None
        call_sid = form.get("CallSid", "")
        if not SID_RE.fullmatch(call_sid):
            return None
        if form.get("AccountSid", "") != (self.settings.twilio_account_sid or ""):
            return None
        if form.get("From", "") != (self.settings.twilio_from or ""):
            return None
        if form.get("To", "") != (self.phone(db, sess.user_id) or "\0"):
            return None
        if sess.call_sid is None:
            # Twilio can fetch the first page before the REST answer gives us the SID.
            sess.call_sid = call_sid
        elif not hmac.compare_digest(sess.call_sid, call_sid):
            return None
        return sess

    def _expired(self, db: Session, sess: RemoteApprovalSession) -> bool:
        if sess.status not in OPEN:
            return True
        if _aware(sess.expires_at) <= now_utc():
            sess.status, sess.completed_at = "expired", now_utc()
            return True
        p = self.broker.get(sess.user_id, sess.conversation_id, sess.approval_id)
        if p is None or p.future.done():
            sess.status, sess.completed_at = "ended", now_utc()
            return True
        return False

    def voice(self, db: Session, sess: RemoteApprovalSession) -> str:
        if self._expired(db, sess):
            return hangup("This is Vero. That request is no longer waiting. Goodbye.")
        if self.locked(self.prefs(db, sess.user_id)):
            sess.status, sess.completed_at = "locked", now_utc()
            return hangup("This is Vero. Remote approval is locked for now. Goodbye.")
        return self._ask_pin(sess.id, "This is Vero. Something is waiting for your approval.")

    def _ask_pin(self, session_id: str, intro: str) -> str:
        gather = (
            f'<Gather input="dtmf" numDigits="{PIN_MAX}" finishOnKey="#" timeout="10" '
            f'method="POST" action={quoteattr(self.url(PIN_PATH, session_id))}>'
            + say(f"{intro} Enter your Vero PIN, then press the pound key.")
            + "</Gather>"
        )
        return response(gather + say("No PIN was entered. Goodbye.") + "<Hangup/>")

    def pin(self, db: Session, sess: RemoteApprovalSession, digits: str) -> str:
        if self._expired(db, sess):
            return hangup("That request is no longer waiting. Goodbye.")
        s = self.prefs(db, sess.user_id)
        now = now_utc()
        if self.locked(s, now):
            sess.status, sess.completed_at = "locked", now
            return hangup("Remote approval is locked for now. Goodbye.")
        if sess.status != "pending":
            return hangup("Goodbye.")
        sess.attempts += 1
        ok = bool(digits) and len(digits) <= PIN_MAX and verify_password(s.pin_hash, digits)
        if not ok:
            s.failed_attempts += 1
            audit(db, sess.user_id, "remote_approval.pin_failed", approval=sess.approval_id)
            if s.failed_attempts >= FAILS_BEFORE_LOCK:
                s.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                s.failed_attempts = 0
                sess.status, sess.completed_at = "locked", now
                audit(db, sess.user_id, "remote_approval.locked")
                self._tell_locked(db, sess.user_id)
                return hangup("Too many wrong PINs. Remote approval is locked. Goodbye.")
            if sess.attempts >= TRIES_PER_CALL:
                sess.status, sess.completed_at = "failed", now
                return hangup("That PIN is not right. Goodbye.")
            return self._ask_pin(sess.id, "That PIN is not right.")
        s.failed_attempts = 0
        sess.status = "verified"
        p = self.broker.get(sess.user_id, sess.conversation_id, sess.approval_id)
        tool = tool_words(p.tool) if p is not None else "a tool"
        gather = (
            f'<Gather input="dtmf" numDigits="1" timeout="10" method="POST" '
            f"action={quoteattr(self.url(DECIDE_PATH, sess.id))}>"
            + say(
                f"Thank you. Vero wants to use {tool}. The details are in Vero.",
                "Press 1 to approve. Press 2 to deny.",
            )
            + "</Gather>"
        )
        return response(gather + say("Nothing was decided. Goodbye.") + "<Hangup/>")

    def decide(self, db: Session, sess: RemoteApprovalSession, digits: str) -> str:
        if self._expired(db, sess):
            return hangup("That request is no longer waiting. Nothing was decided. Goodbye.")
        if sess.status != "verified":
            return hangup("Goodbye.")
        if digits not in ("1", "2"):
            sess.status, sess.completed_at = "ended", now_utc()
            return hangup("Nothing was decided. Goodbye.")
        p = self.broker.get(sess.user_id, sess.conversation_id, sess.approval_id)
        if p is None or not hmac.compare_digest(pending_hash(p), sess.action_hash):
            sess.status, sess.completed_at = "failed", now_utc()
            audit(db, sess.user_id, "remote_approval.mismatch", approval=sess.approval_id)
            return hangup("That request changed. Nothing was decided. Goodbye.")
        decision: Decision = "allow" if digits == "1" else "deny"
        if not self.broker.resolve(sess.user_id, sess.conversation_id, sess.approval_id, decision):
            sess.status, sess.completed_at = "ended", now_utc()
            return hangup("It was already decided in Vero. Goodbye.")
        sess.status = "approved" if decision == "allow" else "denied"
        sess.completed_at = now_utc()
        audit(
            db,
            sess.user_id,
            "tool.approved" if decision == "allow" else "tool.rejected",
            approval=sess.approval_id,
            tool=p.tool,
            via="phone",
        )
        return hangup("Approved. Goodbye." if decision == "allow" else "Denied. Goodbye.")

    def call_ended(self, db: Session, sess: RemoteApprovalSession) -> None:
        if sess.status in OPEN:
            sess.status, sess.completed_at = "ended", now_utc()

    def _tell_locked(self, db: Session, user_id: str) -> None:
        if self.notify is None:
            return
        try:
            self.notify.notify(
                db,
                user_id,
                "security",
                "Remote approval locked",
                f"Too many wrong PINs on approval calls. It's locked for {LOCK_MINUTES} "
                "minutes. If that wasn't you, change your PIN.",
                "/?panel=settings",
                level="important",
            )
        except Exception:
            log.exception("couldn't notify about the lockout")
