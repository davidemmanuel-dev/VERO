"""The user's local time, told to the model with each message.

"Tomorrow at 9", "in two hours" and "this evening" need a clock and a time zone, not just
a date. The note travels with the message, not the system prompt: it changes every minute,
which would end a resumed session and the prompt cache each time.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session

from vero.models import NotifySettings

OPEN, CLOSE = "<now>", "</now>"


def find_zone(name: str | None) -> ZoneInfo | None:
    """The zone, or None if the name is missing or not a real one."""
    try:
        return ZoneInfo(name) if name else None
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def user_zone(db: Session, user_id: str, sent: str | None) -> ZoneInfo | None:
    """What the browser sent with the message, else the zone saved with the user's
    notification settings (Telegram sends none). "UTC" there is only the default."""
    found = find_zone(sent)
    if found is None:
        saved = db.get(NotifySettings, user_id)
        if saved is not None and saved.timezone != "UTC":
            found = find_zone(saved.timezone)
    return found


def now_block(tz: ZoneInfo | None, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    local = now.astimezone(tz or UTC)
    offset = local.strftime("%z")
    when = f"{local:%A} {local.day} {local:%B %Y}, {local:%H:%M}"
    if tz is None:
        where = "UTC. The user's own time zone isn't known: ask for it if a time depends on it"
    else:
        where = f"{tz.key}, UTC{offset[:3]}:{offset[3:5]}, the user's local time"
    return (
        f"{OPEN}{when} ({where}). Work out times like 'tomorrow at 9' or 'in two hours' "
        f"from this, and give tools times with this offset.{CLOSE}\n\n"
    )
