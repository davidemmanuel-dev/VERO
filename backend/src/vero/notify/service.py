"""Notifications: tell the user that a task ran, a watcher saw something, or a reminder is due.

Every notification goes to the in-app list. It is also sent on the channels chosen for that
task or watcher (or the user's defaults): Web Push to their browsers, email to an address
they verified with a code, or the Telegram account they paired. During quiet hours those are
held and sent when the quiet hours end; the in-app list still gets it at once.

What is sent is written by Vero's own templates (a task's name, "3 actions wait for your
approval", a watcher's kind): never text from a web page, an email or the model, so an
outside page can't put a message (or a phishing link) on the user's phone. The one exception
is who a phone message is from (services/phone.py): a short name with links, addresses and
numbers taken out, which the phone had already shown. The details stay
in Vero, behind the login. Sending to the user's own verified channels is not an action on
their behalf, so it needs no approval; it can't reach anyone else.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
import secrets
import smtplib
import ssl
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, time, timedelta
from email.message import EmailMessage
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from vero.config import Settings
from vero.db import Database
from vero.models import (
    FollowUp,
    Notification,
    NotifySettings,
    PushSubscription,
    ScheduledTask,
    TelegramLink,
    Todo,
    Watcher,
)
from vero.net.ssrf import safe_transport
from vero.notify import webpush
from vero.notify.calls import Caller, CallError, clean_number
from vero.security.redact import redact

log = logging.getLogger("vero.notify")

CHANNELS = ("push", "email", "telegram")
MAX_ATTEMPTS = 5
KEEP_DAYS = 30
CODE_MINUTES = 15
CODES_PER_HOUR = 5
EMAIL_RE = re.compile(r"^[^@\s\"<>,;]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
# Urgent calls: at most this many in a day (a runaway rule can't ring all night), and a
# number is tried once per alert (an unanswered call isn't repeated).
MAX_CALLS_PER_DAY = 3
CALL_GAP = timedelta(minutes=30)  # at most one call per half hour
# An important alert nobody has seen (bell opened, or "Got it") becomes a call.
ESCALATE_AFTER = timedelta(minutes=10)
RECALL_AFTER = timedelta(minutes=15)  # "Call me again in 15 minutes"
LEVELS = ("normal", "important", "urgent")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

EmailSender = Callable[[str, str, str], Awaitable[None]]


class NotifyError(ValueError):
    """Shown to the user."""


def one_line(text: str, limit: int) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:limit]


PREVIEW_CHARS = 140
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")  # [text](url) -> text
_URL = re.compile(
    r"(?:https?://|www\.)\S+|\b[\w.-]+\.(?:com|net|org|io|ng|co|app|dev|xyz)\b\S*", re.I
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"\+?\d[\d\s().-]{6,}\d")


def preview(text: str, limit: int = PREVIEW_CHARS) -> str:
    """The first words of a check-in for a notification: markdown, links, web and email
    addresses and phone numbers removed (text that came from a web page or an email can't
    become something to tap or call), headings skipped, one line, cut on a word."""
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    s = " ".join(lines) or text
    s = _LINK.sub(r"\1", s)
    s = _URL.sub("", _EMAIL.sub("", s))
    s = _PHONE.sub("", s)
    s = re.sub(r"[*_`>|~]+", "", s)
    s = re.sub(r"(^|\s)[-+]\s+", r"\1", s)  # list bullets
    s = one_line(s, 10_000).strip(" ,;:-")
    if len(s) <= limit:
        return s
    cut = s[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return cut + "…"


def in_quiet_hours(s: NotifySettings, now: datetime) -> bool:
    if not s.quiet_start or not s.quiet_end or s.quiet_start == s.quiet_end:
        return False
    try:
        tz = ZoneInfo(s.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    local = now.astimezone(tz).time()
    start = time.fromisoformat(s.quiet_start)
    end = time.fromisoformat(s.quiet_end)
    return start <= local < end if start < end else (local >= start or local < end)


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def smtp_sender(settings: Settings) -> EmailSender | None:
    if not settings.smtp_host or not settings.smtp_from:
        return None

    def send_sync(to: str, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["From"] = settings.smtp_from
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)
        ctx = ssl.create_default_context()
        password = settings.smtp_password.get_secret_value() if settings.smtp_password else None
        host = settings.smtp_host or ""
        if settings.smtp_security == "ssl":
            with smtplib.SMTP_SSL(host, settings.smtp_port, context=ctx, timeout=20) as s:
                if settings.smtp_username and password:
                    s.login(settings.smtp_username, password)
                s.send_message(msg)
            return
        with smtplib.SMTP(host, settings.smtp_port, timeout=20) as s:
            if settings.smtp_security == "starttls":
                s.starttls(context=ctx)
            if settings.smtp_username and password:
                s.login(settings.smtp_username, password)
            s.send_message(msg)

    async def send(to: str, subject: str, body: str) -> None:
        try:
            await asyncio.to_thread(send_sync, to, subject, body)
        except (OSError, smtplib.SMTPException) as exc:
            raise NotifyError(f"Email not sent ({type(exc).__name__})") from None

    return send


class NotifyService:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        telegram: Any = None,
        push_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.db, self.settings, self.telegram = db, settings, telegram
        self.push_transport = push_transport  # tests; None: the SSRF-safe transport
        self.email_sender: EmailSender | None = smtp_sender(settings)
        self._vapid: webpush.Vapid | None = None
        self._wake = asyncio.Event()
        self.caller = Caller(settings)

    # -- what is available ----------------------------------------------------------------
    @property
    def vapid(self) -> webpush.Vapid:
        if self._vapid is None:
            subject = self.settings.vapid_subject or self.settings.public_origin
            if not subject.startswith(("mailto:", "https://")):
                subject = "mailto:vero@localhost"
            self._vapid = webpush.load_vapid(self.settings.data_dir / "vapid_private.pem", subject)
        return self._vapid

    def channels_available(self) -> list[str]:
        out = ["push"]
        if self.email_sender is not None:
            out.append("email")
        if self.telegram is not None and getattr(self.telegram, "available", False):
            out.append("telegram")
        return out

    def prefs(self, db: Session, user_id: str) -> NotifySettings:
        s = db.get(NotifySettings, user_id)
        if s is None:
            s = NotifySettings(
                user_id=user_id,
                channels=["push"],
                timezone="UTC",
                email_verified=False,
                code_attempts=0,
                codes_sent=0,
            )
            db.add(s)
            db.flush()
        return s

    # -- making one -------------------------------------------------------------------------
    def notify(
        self,
        db: Session,
        user_id: str,
        kind: str,
        title: str,
        body: str = "",
        link: str = "/",
        channels: list[str] | None = None,
        level: str = "normal",
    ) -> Notification:
        """Adds a notification (the caller commits) and wakes the sender. `level`
        "urgent": also a phone call now; "important": a call if it isn't seen within
        ESCALATE_AFTER. Calls only if the user turned them on and confirmed their number."""
        s = self.prefs(db, user_id)
        wanted = s.channels if channels is None else channels
        pending = [c for c in dict.fromkeys(wanted) if c in self.channels_available()]
        level = level if level in LEVELS else "normal"
        calls = self.can_call(s)
        if level == "urgent" and calls:
            pending.append("call")
        if not link.startswith("/") or link.startswith("//"):
            link = "/"
        n = Notification(
            user_id=user_id,
            kind=kind,
            title=one_line(title, 200),
            body=one_line(body, 500),
            link=link[:200],
            pending=pending,
            delivered={},
            attempts=0,
            level=level,
            escalate_at=(
                datetime.now(UTC) + ESCALATE_AFTER if level == "important" and calls else None
            ),
        )
        db.add(n)
        db.flush()
        self._wake.set()
        return n

    def task_ran(
        self, db: Session, task: ScheduledTask, ok: bool, actions: int, output: str = ""
    ) -> None:
        """`output`: the run's text. Only a check-in or review shows its first words, only if
        the user keeps previews on, and never a private task's (local-only content)."""
        if ok and actions:
            body = f"{actions} action{'s' if actions != 1 else ''} wait for your approval."
        elif ok:
            body = "The result is ready in Vero."
        else:
            body = "The run failed. Open Vero to see why."
        if ok and task.review and not task.private and self.prefs(db, task.user_id).previews:
            first = preview(output)
            if first:
                body = first if not actions else f"{first} · {body}"
        link = f"/?chat={task.conversation_id}" if task.conversation_id else "/?panel=tasks"
        self.notify(
            db, task.user_id, "task", f"{task.name}", body, link, channels=task.notify_channels
        )

    def can_call(self, s: NotifySettings) -> bool:
        return bool(self.caller.available and s.calls_enabled and s.phone and s.phone_verified)

    def follow_up_replied(self, db: Session, f: FollowUp) -> None:
        """Only for an urgent follow-up: the user asked to hear at once."""
        self.notify(db, f.user_id, "reply", f"{f.who} replied",
                    f"About: {f.what}. Vero didn't open the email.", "/?panel=today",
                    level="urgent")  # fmt: skip

    def watcher_saw(self, db: Session, w: Watcher, kind: str) -> None:
        body = {
            "changed": "The page changed.",
            "price": "The price dropped below your limit.",
            "keyword": f'"{one_line(w.keyword or "", 60)}" appeared on the page.',
            "paused": "Paused after checks failed.",
        }.get(kind, "Something changed.")
        self.notify(
            db, w.user_id, "watcher", w.name, body, "/?panel=watchers",
            channels=w.notify_channels,
            level="urgent" if w.urgent and kind != "paused" else "normal",
        )  # fmt: skip

    # -- email address --------------------------------------------------------------------
    async def start_email(self, user_id: str, address: str) -> None:
        address = address.strip()
        if not EMAIL_RE.fullmatch(address) or len(address) > 254:
            raise NotifyError("That doesn't look like an email address")
        if self.email_sender is None:
            raise NotifyError("Email isn't set up on this server")
        now = datetime.now(UTC)
        code = f"{secrets.randbelow(1_000_000):06d}"
        with self.db.session() as db:
            s = self.prefs(db, user_id)
            window = s.codes_window
            if window is None or now - _aware(window) > timedelta(hours=1):
                s.codes_window, s.codes_sent = now, 0
            if s.codes_sent >= CODES_PER_HOUR:
                raise NotifyError("Too many codes sent; try again in an hour")
            s.codes_sent += 1
            s.email, s.email_verified = address, False
            s.code_hash = _hash(code)
            s.code_expires_at = now + timedelta(minutes=CODE_MINUTES)
            s.code_attempts = 0
            db.commit()
        await self.email_sender(
            address,
            "Your Vero confirmation code",
            f"Your code is {code}. It works for {CODE_MINUTES} minutes.\n\n"
            "If you didn't ask for it, ignore this email.",
        )

    def verify_email(self, db: Session, user_id: str, code: str) -> None:
        s = self.prefs(db, user_id)
        now = datetime.now(UTC)
        if not s.code_hash or not s.code_expires_at or now > _aware(s.code_expires_at):
            raise NotifyError("No code is waiting; send a new one")
        if s.code_attempts >= 5:
            raise NotifyError("Too many wrong codes; send a new one")
        s.code_attempts += 1
        if not hmac.compare_digest(s.code_hash, _hash(code.strip())):
            raise NotifyError("Wrong code")
        s.email_verified, s.code_hash, s.code_expires_at = True, None, None

    # -- phone number ---------------------------------------------------------------------
    def _count_code(self, s: NotifySettings, now: datetime) -> None:
        window = s.codes_window
        if window is None or now - _aware(window) > timedelta(hours=1):
            s.codes_window, s.codes_sent = now, 0
        if s.codes_sent >= CODES_PER_HOUR:
            raise NotifyError("Too many codes or test calls; try again in an hour")
        s.codes_sent += 1

    async def start_phone(self, user_id: str, raw: str) -> None:
        """Calls the number and reads out a code; it's confirmed when the code comes back."""
        if not self.caller.available:
            raise NotifyError("Calls aren't set up on this server")
        try:
            number = clean_number(raw)
        except CallError as exc:
            raise NotifyError(str(exc)) from None
        now = datetime.now(UTC)
        code = f"{secrets.randbelow(1_000_000):06d}"
        with self.db.session() as db:
            s = self.prefs(db, user_id)
            self._count_code(s, now)
            s.phone, s.phone_verified = number, False
            s.phone_code_hash = _hash(code)
            s.phone_code_expires_at = now + timedelta(minutes=CODE_MINUTES)
            s.phone_code_attempts = 0
            db.commit()
        digits = ", ".join(code)
        try:
            await self.caller.call(number, f"This is Vero. Your code is {digits}.")
        except CallError as exc:
            raise NotifyError(str(exc)) from None

    def verify_phone(self, db: Session, user_id: str, code: str) -> None:
        s = self.prefs(db, user_id)
        now = datetime.now(UTC)
        if not s.phone_code_hash or not s.phone_code_expires_at:
            raise NotifyError("No code is waiting; ask for a new call")
        if now > _aware(s.phone_code_expires_at):
            raise NotifyError("No code is waiting; ask for a new call")
        if s.phone_code_attempts >= 5:
            raise NotifyError("Too many wrong codes; ask for a new call")
        s.phone_code_attempts += 1
        if not hmac.compare_digest(s.phone_code_hash, _hash(code.strip())):
            raise NotifyError("Wrong code")
        s.phone_verified, s.phone_code_hash, s.phone_code_expires_at = True, None, None
        s.calls_enabled = True  # confirming the number is asking for calls

    def forget_phone(self, db: Session, user_id: str) -> None:
        s = self.prefs(db, user_id)
        s.phone = s.phone_code_hash = s.phone_code_expires_at = None
        s.phone_verified = s.calls_enabled = False

    async def test_call(self, user_id: str) -> None:
        with self.db.session() as db:
            s = self.prefs(db, user_id)
            if not (s.phone and s.phone_verified):
                raise NotifyError("Confirm your number first")
            self._count_code(s, datetime.now(UTC))
            number, words = s.phone, self._words(s, "This is a test call",
                                                 "Calls from Vero work.")  # fmt: skip
            db.commit()
        try:
            await self.caller.call(number, words)
        except CallError as exc:
            raise NotifyError(str(exc)) from None

    @staticmethod
    def _words(s: NotifySettings, title: str, body: str) -> str:
        name = one_line(s.call_name or "", 40) or "there"
        if not s.call_details:  # nothing private, even if voicemail answers
            return f"Hello {name}. This is Vero. Something needs you. Open Vero when you can."
        return f"Hello {name}. This is Vero. {title}. {body} Open Vero when you can."

    # -- sending ----------------------------------------------------------------------------
    async def _push(self, db: Session, n: Notification) -> None:
        subs = list(
            db.scalars(select(PushSubscription).where(PushSubscription.user_id == n.user_id))
        )
        if not subs:
            raise NotifyError("No browser is subscribed")
        payload = {"title": n.title, "body": n.body, "url": n.link, "tag": n.id}
        sent = 0
        for sub in subs:
            try:
                await webpush.send(
                    self.vapid,
                    sub.endpoint,
                    sub.p256dh,
                    sub.auth,
                    payload,
                    self.push_transport or safe_transport(),
                )
                sent += 1
            except webpush.SubscriptionGone:
                db.delete(sub)
            except webpush.PushError as exc:
                log.warning("push failed: %s", redact(str(exc)))
        if not sent:
            raise NotifyError("No browser accepted it")

    async def _email(self, db: Session, n: Notification) -> None:
        s = self.prefs(db, n.user_id)
        if self.email_sender is None or not s.email or not s.email_verified:
            raise NotifyError("No verified email address")
        url = f"{self.settings.public_origin}{n.link}"
        text = f"{n.title}\n{n.body}\n\nOpen Vero: {url}\n"
        await self.email_sender(s.email, f"Vero: {n.title}", text)

    async def _call(self, db: Session, n: Notification) -> None:
        s = self.prefs(db, n.user_id)
        if not self.can_call(s) or not s.phone:
            raise NotifyError("Calls are off")
        now = datetime.now(UTC)
        s.last_call_at = now  # the half-hour gap counts from the try, even a failed one
        sid = await self.caller.call(s.phone, self._words(s, n.title, n.body))
        n.call_sid, n.call_status, n.call_at = sid or None, "placed", now

    def _calls_today(self, db: Session, user_id: str, now: datetime) -> int:
        recent = db.scalars(
            select(Notification.delivered).where(
                Notification.user_id == user_id,
                Notification.created_at > now - timedelta(days=1),
            )
        )
        return sum(1 for d in recent if (d or {}).get("call") == "sent")

    async def _telegram(self, db: Session, n: Notification) -> None:
        link = db.scalar(select(TelegramLink).where(TelegramLink.user_id == n.user_id))
        if link is None or self.telegram is None or not self.telegram.available:
            raise NotifyError("Telegram isn't paired")
        await self.telegram.bot().send(link.chat_id, f"🔔 {n.title}\n{n.body}")

    async def dispatch_once(self, now: datetime | None = None) -> int:
        """Sends what is waiting (outside quiet hours). Returns how many were sent."""
        now = now or datetime.now(UTC)
        sent = 0
        with self.db.session() as db:
            waiting = list(
                db.scalars(
                    select(Notification)
                    .where(Notification.attempts < MAX_ATTEMPTS)
                    .where(Notification.created_at > now - timedelta(days=3))
                    .order_by(Notification.created_at)
                    .limit(200)
                )
            )
            for n in waiting:
                if not n.pending:
                    continue
                prefs = self.prefs(db, n.user_id)
                now_list = list(n.pending)
                held: list[str] = []
                if in_quiet_hours(prefs, now):
                    # An urgent call may ring at night if the user said so; the rest waits.
                    night = ["call"] if prefs.call_at_night and "call" in n.pending else []
                    held = [c for c in n.pending if c not in night]
                    now_list = night
                    n.delivered = {**n.delivered, **{c: "held (quiet hours)" for c in held}}
                    if not now_list:
                        continue
                left: list[str] = list(held)
                senders = {"push": self._push, "email": self._email,
                           "telegram": self._telegram, "call": self._call}  # fmt: skip
                done = dict(n.delivered)
                for ch in now_list:
                    if ch == "call" and self._calls_today(db, n.user_id, now) >= MAX_CALLS_PER_DAY:
                        done[ch] = f"skipped ({MAX_CALLS_PER_DAY} calls in a day)"
                        continue
                    last = prefs.last_call_at
                    if ch == "call" and last is not None and now - _aware(last) < CALL_GAP:
                        done[ch] = "skipped (called less than 30 minutes ago)"
                        continue
                    send = senders[ch]
                    try:
                        await send(db, n)
                        done[ch] = "sent"
                        sent += 1
                    except Exception as exc:  # one channel failing must not stop the others
                        done[ch] = f"failed: {redact(str(exc))[:120]}"
                        if ch != "call":  # a call is tried once
                            left.append(ch)
                    if ch == "call":
                        n.delivered = dict(done)
                        db.flush()  # counted for the next alert in this round
                n.delivered = done
                if now_list:
                    n.attempts += 1
                n.pending = left if n.attempts < MAX_ATTEMPTS else []
            db.commit()
        return sent

    # -- escalation and missed calls --------------------------------------------------------
    def escalate_once(self, now: datetime | None = None) -> int:
        """Important alerts nobody has seen become calls; "call me again" ones ring again.
        Returns how many calls were queued."""
        now = now or datetime.now(UTC)
        queued = 0
        with self.db.session() as db:
            due = db.scalars(
                select(Notification).where(
                    Notification.acked_at.is_(None),
                    (Notification.escalate_at <= now) | (Notification.recall_at <= now),
                )
            ).all()
            for n in due:
                recall = n.recall_at is not None and _aware(n.recall_at) <= now
                seen = n.read_at is not None and not recall
                n.escalate_at = None
                if recall:
                    n.recall_at = None
                if (
                    seen
                    or "call" in (n.pending or [])
                    or not self.can_call(self.prefs(db, n.user_id))
                ):
                    continue
                if n.call_sid is not None and not recall:
                    continue
                n.pending = [*(n.pending or []), "call"]
                n.attempts = min(n.attempts, MAX_ATTEMPTS - 1)
                n.call_sid = n.call_status = None
                why = "calling again" if recall else "not seen in 10 minutes"
                n.delivered = {**n.delivered, "call": why}
                queued += 1
            db.commit()
        if queued:
            self._wake.set()
        return queued

    async def check_calls_once(self, now: datetime | None = None) -> int:
        """Reads back how placed calls ended (no webhook). A missed one (no answer, busy,
        voicemail) is told on the usual channels and stays on the Today list. Returns how
        many were missed."""
        now = now or datetime.now(UTC)
        missed = 0
        with self.db.session() as db:
            placed = db.scalars(
                select(Notification).where(
                    Notification.call_status == "placed",
                    Notification.call_at <= now - timedelta(seconds=60),
                    Notification.call_at > now - timedelta(days=1),
                )
            ).all()
            for n in placed:
                outcome = await self.caller.outcome(n.call_sid or "")
                if outcome is None:
                    if n.call_at is not None and now - _aware(n.call_at) > timedelta(minutes=15):
                        n.call_status = "unknown"
                    continue
                n.call_status = outcome
                if outcome == "missed":
                    missed += 1
                    self.notify(db, n.user_id, "missed_call", f"Missed call from Vero: {n.title}",
                                n.body or "Open Vero to see it.", n.link)  # fmt: skip
            db.commit()
        return missed

    def needs_you(self, db: Session, user_id: str) -> list[Notification]:
        """Urgent and important alerts (and missed calls) not yet acknowledged."""
        since = datetime.now(UTC) - timedelta(days=2)
        return list(
            db.scalars(
                select(Notification)
                .where(
                    Notification.user_id == user_id,
                    Notification.acked_at.is_(None),
                    Notification.created_at > since,
                    Notification.level.in_(("urgent", "important"))
                    | (Notification.kind == "missed_call"),
                )
                .order_by(Notification.created_at.desc())
                .limit(20)
            )
        )

    def _mine(self, db: Session, user_id: str, nid: str) -> Notification:
        n = db.get(Notification, nid)
        if n is None or n.user_id != user_id:
            raise NotifyError("Not found")
        return n

    def ack(self, db: Session, user_id: str, nid: str) -> None:
        """ "Got it": no more calls about it, and it leaves the Today list."""
        n = self._mine(db, user_id, nid)
        n.acked_at = n.acked_at or datetime.now(UTC)
        n.read_at = n.read_at or n.acked_at
        n.escalate_at = n.recall_at = None
        if "call" in (n.pending or []):
            n.pending = [c for c in n.pending if c != "call"]
            n.delivered = {**n.delivered, "call": "not needed (seen)"}
        if n.kind == "missed_call":  # and the alerts Vero called about
            for other in db.scalars(select(Notification).where(
                Notification.user_id == user_id, Notification.acked_at.is_(None),
                Notification.call_sid.is_not(None),
                Notification.created_at <= n.created_at,
            )):  # fmt: skip
                other.acked_at = n.acked_at

    def call_again(self, db: Session, user_id: str, nid: str) -> None:
        """ "Call me again in 15 minutes", once per alert."""
        n = self._mine(db, user_id, nid)
        if not self.can_call(self.prefs(db, user_id)):
            raise NotifyError("Calls are off")
        if n.delivered.get("recall"):
            raise NotifyError("Vero already called back about this once")
        n.recall_at = datetime.now(UTC) + RECALL_AFTER
        n.delivered = {**n.delivered, "recall": "asked"}

    def reminders_once(self, now: datetime | None = None) -> int:
        now = now or datetime.now(UTC)
        with self.db.session() as db:
            due = list(
                db.scalars(
                    select(Todo).where(
                        Todo.done.is_(False),
                        Todo.remind_at.is_not(None),
                        Todo.remind_at <= now,
                        Todo.reminded_at.is_(None),
                    )
                )
            )
            for t in due:
                t.reminded_at = now
                late = now - _aware(t.remind_at or now) > timedelta(days=1)
                self.notify(
                    db,
                    t.user_id,
                    "reminder",
                    f"Reminder: {t.title}",
                    "This was due a while ago." if late else "",
                    "/",
                )
            # The in-app list keeps a month.
            for old in db.scalars(
                select(Notification).where(
                    Notification.created_at < now - timedelta(days=KEEP_DAYS)
                )
            ):
                db.delete(old)
            db.commit()
            return len(due)

    async def loop(self) -> None:
        while True:
            try:
                self.reminders_once()
                self.escalate_once()
                await self.dispatch_once()
                await self.check_calls_once()
            except Exception:
                log.exception("notification round failed")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=30)
                await asyncio.sleep(1)  # let the commit that woke us land
            except TimeoutError:
                pass


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def valid_hhmm(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    if not HHMM.fullmatch(value or ""):
        raise NotifyError("Use a time like 22:00")
    return value
