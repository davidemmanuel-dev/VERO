"""Vero Phone: message notifications an Android phone passes on.

Safety model (docs/phone-alerts.md):
- The phone app only ever sends; Vero can ask nothing of it. It can't reply, open a chat
  or touch the phone.
- Only the apps in APPS are accepted, whatever a phone sends. Banks, SMS and authenticator
  apps are not in the list, so one-time codes have no way in.
- By default only the app and the sender are kept. The text of a message is stored only
  after the person switches previews on for that phone, and never when it looks like a
  code or like instructions to an assistant.
- Everything is outside content: cleaned, fenced as data for the model, and gone after
  KEEP. Switching previews off deletes the texts; removing the phone deletes the lot.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from vero.models import Device, Notification, PhoneMessage
from vero.notify.service import one_line, preview
from vero.security.injection import scan

# Android package -> the name shown.
APPS: dict[str, str] = {
    "com.whatsapp": "WhatsApp",
    "com.whatsapp.w4b": "WhatsApp Business",
    "org.telegram.messenger": "Telegram",
    "com.instagram.android": "Instagram",
    "com.facebook.orca": "Messenger",
    "com.facebook.katana": "Facebook",
    "com.twitter.android": "X",
    "com.snapchat.android": "Snapchat",
    "com.zhiliaoapp.musically": "TikTok",
    "com.linkedin.android": "LinkedIn",
    "com.discord": "Discord",
    "com.Slack": "Slack",
    "org.thoughtcrime.securesms": "Signal",
    "com.microsoft.teams": "Teams",
}

KEEP = timedelta(days=2)
MAX_KEPT = 1000  # per person
MAX_BATCH = 50
SENDER_CHARS = 60
TEXT_CHARS = 200
UNKNOWN = "a new number"  # a sender that is only a phone number, a link or nothing
# One alert per person and app in this time; older messages (the phone was offline) and
# anything over the hourly limit are kept for the check-in, without an alert.
ALERT_GAP = timedelta(minutes=10)
FRESH = timedelta(minutes=15)
ALERTS_PER_HOUR = 20
OVERNIGHT = timedelta(hours=14)
KIND = "message"

# "Your code is 123456", "G-482910", "OTP: 9921", "123 456 is your WhatsApp code".
_CODE_WORD = re.compile(
    r"\b(code|otp|pin|passcode|password|passwd|verification|verify|2fa|token|cvv|log\s?-?in)\b",
    re.IGNORECASE,
)
_CODE = re.compile(r"\d[\d\s-]{2,}\d")


@dataclass(frozen=True)
class Incoming:
    key: str
    app: str  # package
    sender: str
    text: str
    at: datetime


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def clean_sender(raw: str) -> str:
    """A name safe to show: no links, addresses or numbers, one line, nothing that reads
    like instructions."""
    if scan(raw):
        return UNKNOWN
    return preview(raw, SENDER_CHARS) or UNKNOWN


def clean_text(raw: str) -> str:
    """The first words of a message, or nothing if it could be a code or an instruction."""
    if (_CODE_WORD.search(raw) and _CODE.search(raw)) or scan(raw):
        return ""
    return preview(raw, TEXT_CHARS)


def receive(
    db: Session, device: Device, items: list[Incoming], notifier: Any, now: datetime | None = None
) -> int:
    """Stores what's new and tells the person. Returns how many were kept."""
    now = now or datetime.now(UTC)
    device.last_seen_at = now
    if device.paused:
        return 0
    prune(db, device.user_id, now)
    kept = 0
    for it in items[:MAX_BATCH]:
        app = APPS.get(it.app)
        at = min(_aware(it.at), now)
        if app is None or now - at > KEEP:
            continue
        key = hashlib.sha256(it.key.encode()).hexdigest()
        if db.scalar(
            select(PhoneMessage.id).where(
                PhoneMessage.device_id == device.id, PhoneMessage.key == key
            )
        ):
            continue
        sender = clean_sender(it.sender)
        alert = device.alerts and now - at <= FRESH and _may_alert(db, device, app, sender, now)
        db.add(
            PhoneMessage(
                user_id=device.user_id,
                device_id=device.id,
                key=key,
                app=app,
                sender=sender,
                text=clean_text(it.text) if device.previews else "",
                received_at=at,
            )
        )
        db.flush()
        kept += 1
        if alert:
            # Never by Telegram: the phone would report Vero's own message as a new one.
            channels = [c for c in notifier.prefs(db, device.user_id).channels if c != "telegram"]
            notifier.notify(
                db, device.user_id, KIND, f"New {app} message", f"From {sender}.", "/?panel=today",
                channels=channels,
            )  # fmt: skip
    return kept


def _may_alert(db: Session, device: Device, app: str, sender: str, now: datetime) -> bool:
    recent = db.scalar(
        select(PhoneMessage.id)
        .where(
            PhoneMessage.user_id == device.user_id,
            PhoneMessage.app == app,
            PhoneMessage.sender == sender,
            PhoneMessage.received_at > now - ALERT_GAP,
        )
        .limit(1)
    )
    if recent is not None:
        return False
    sent = db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(
            Notification.user_id == device.user_id,
            Notification.kind == KIND,
            Notification.created_at > now - timedelta(hours=1),
        )
    )
    return (sent or 0) < ALERTS_PER_HOUR


def prune(db: Session, user_id: str, now: datetime) -> None:
    db.execute(
        delete(PhoneMessage).where(
            PhoneMessage.user_id == user_id, PhoneMessage.received_at < now - KEEP
        )
    )
    extra = list(
        db.scalars(
            select(PhoneMessage.id)
            .where(PhoneMessage.user_id == user_id)
            .order_by(PhoneMessage.received_at.desc())
            .offset(MAX_KEPT - MAX_BATCH)
        )
    )
    if extra:
        db.execute(delete(PhoneMessage).where(PhoneMessage.id.in_(extra)))


def forget_texts(db: Session, device_id: str) -> None:
    db.execute(update(PhoneMessage).where(PhoneMessage.device_id == device_id).values(text=""))


def has_phone(db: Session, user_id: str) -> bool:
    return (
        db.scalar(
            select(Device.id).where(Device.user_id == user_id, Device.kind == "phone").limit(1)
        )
        is not None
    )


def lines(db: Session, user_id: str, since: datetime, tz: ZoneInfo, limit: int = 25) -> list[str]:
    """Messages since then, grouped by app and sender, newest first, as fact lines."""
    rows = db.scalars(
        select(PhoneMessage)
        .where(PhoneMessage.user_id == user_id, PhoneMessage.received_at >= since)
        .order_by(PhoneMessage.received_at.desc())
    )
    groups: dict[tuple[str, str], list[PhoneMessage]] = {}
    for m in rows:
        groups.setdefault((m.app, m.sender), []).append(m)
    out = []
    for (app, sender), ms in list(groups.items())[:limit]:
        last = _aware(ms[0].received_at).astimezone(tz)
        n = f"{len(ms)} messages" if len(ms) > 1 else "1 message"
        texts = [one_line(m.text, 120) for m in ms[:3] if m.text]
        said = f': "{" / ".join(reversed(texts))}"' if texts else ""
        out.append(f"- {app}, {sender}: {n}, last {last:%a %H:%M}{said}")
    if len(groups) > limit:
        out.append(f"({len(groups) - limit} more people not listed)")
    return out
