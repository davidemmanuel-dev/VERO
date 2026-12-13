"""Security alerts: a sign-in from a new device, repeated failed sign-ins, unusual spend.

Alerts go through the notification service (bell, plus the person's push / email /
Telegram choices) and are written to the audit log. Text in them comes only from Vero
itself (browser and system names from a fixed list, an IP address, counts and sums).
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vero.config import Settings
from vero.models import AuditLog, KnownDevice, UsageEvent, User, utcnow
from vero.services.audit import audit

log = logging.getLogger("vero.alerts")

FAILED_WINDOW = timedelta(minutes=15)
SPEND_BASELINE_DAYS = 14

Notify = Callable[[Session, str, str, str, str], object]  # db, user_id, title, body, link

_BROWSERS = (
    ("Edg/", "Edge"),
    ("OPR/", "Opera"),
    ("Firefox/", "Firefox"),
    ("SamsungBrowser/", "Samsung Internet"),
    ("Chrome/", "Chrome"),
    ("Safari/", "Safari"),
)
_SYSTEMS = (
    ("Android", "Android"),
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Windows", "Windows"),
    ("Mac OS X", "macOS"),
    ("Macintosh", "macOS"),
    ("CrOS", "ChromeOS"),
    ("Linux", "Linux"),
)


def device_label(user_agent: str) -> str:
    """ "Chrome on Windows": from a fixed list, never the raw header."""
    ua = user_agent or ""
    browser = next((name for key, name in _BROWSERS if key in ua), "Unknown browser")
    system = next((name for key, name in _SYSTEMS if key in ua), "unknown system")
    return f"{browser} on {system}"


def admin_ids(db: Session) -> list[str]:
    return list(db.scalars(select(User.id).where(User.role.in_(("owner", "admin")))))


def on_login(db: Session, notify: Notify, user: User, user_agent: str, ip: str) -> bool:
    """Remember the device; alert the person if it's new (not on their first sign-in).
    True if an alert was sent. The caller commits."""
    label = device_label(user_agent)
    fp = hashlib.sha256(f"{user.id}\x00{label}".encode()).hexdigest()
    now = utcnow()
    known = db.scalar(
        select(KnownDevice).where(KnownDevice.user_id == user.id, KnownDevice.fingerprint == fp)
    )
    if known is not None:
        known.last_seen, known.last_ip = now, ip[:64]
        return False
    first = db.scalar(select(func.count()).where(KnownDevice.user_id == user.id)) == 0
    db.add(KnownDevice(user_id=user.id, fingerprint=fp, label=label, last_ip=ip[:64]))
    if first:
        return False
    audit(db, user.id, "alert.new_device", device=label, ip=ip)
    notify(
        db,
        user.id,
        f"New sign-in: {label}",
        f"Your Vero account was signed in from {label} (IP {ip}). If this wasn't you, change "
        "your password and turn on two-factor authentication.",
        "/?panel=settings",
    )
    return True


def on_login_failed(
    db: Session, notify: Notify, settings: Settings, user: User | None, ip: str
) -> bool:
    """Alert once when failures reach the threshold within 15 minutes: to the person and
    the owner and admins (by account), or the owner and admins (unknown names, by IP).
    Call after the failure is audited. The caller commits."""
    threshold = min(settings.alert_failed_logins, settings.login_max_attempts)
    if threshold <= 0:
        return False
    since = utcnow() - FAILED_WINDOW
    q = select(AuditLog.detail).where(
        AuditLog.action.in_(("auth.login_failed", "auth.mfa_failed")),
        AuditLog.created_at >= since,
    )
    if user is not None:
        count = len(db.scalars(q.where(AuditLog.user_id == user.id)).all())
        who = f"the account {user.username}"
    else:
        rows = db.scalars(q.where(AuditLog.user_id.is_(None))).all()
        count = sum(1 for d in rows if isinstance(d, dict) and d.get("ip") == ip)
        who = "names that don't exist"
    if count != threshold:  # exactly once per burst
        return False
    audit(db, user.id if user else None, "alert.failed_logins", count=count, ip=ip)
    title = f"{count} failed sign-ins in 15 minutes"
    body = f"{count} wrong passwords or codes for {who}, the last from IP {ip}."
    targets = set(admin_ids(db))
    if user is not None:
        targets.add(user.id)
    for uid in targets:
        notify(db, uid, title, body, "/?panel=settings")
    return True


def check_spend(db: Session, notify: Notify, settings: Settings) -> bool:
    """Alert the owner and admins once a day when today's spend is well above normal:
    more than `alert_spend_factor` times the average day of the last two weeks, and at
    least `alert_spend_min_usd`. The caller commits."""
    if settings.alert_spend_factor <= 0:
        return False
    now = utcnow()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    spent_today = float(
        db.scalar(select(func.sum(UsageEvent.cost_usd)).where(UsageEvent.created_at >= today))
        or 0.0
    )
    if spent_today < settings.alert_spend_min_usd:
        return False
    start = today - timedelta(days=SPEND_BASELINE_DAYS)
    before = float(
        db.scalar(
            select(func.sum(UsageEvent.cost_usd)).where(
                UsageEvent.created_at >= start, UsageEvent.created_at < today
            )
        )
        or 0.0
    )
    average = before / SPEND_BASELINE_DAYS
    if spent_today <= settings.alert_spend_factor * average:
        return False
    already = db.scalar(
        select(func.count()).where(
            AuditLog.action == "alert.unusual_spend", AuditLog.created_at >= today
        )
    )
    if already:
        return False
    audit(
        db,
        None,
        "alert.unusual_spend",
        today_usd=round(spent_today, 2),
        average_usd=round(average, 2),
    )
    for uid in admin_ids(db):
        notify(
            db,
            uid,
            f"Unusual spend today: ${spent_today:.2f}",
            f"An average day in the last two weeks cost ${average:.2f}. See Usage and cost "
            "for what used it.",
            "/?panel=usage",
        )
    return True
