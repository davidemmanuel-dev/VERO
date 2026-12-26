"""Read-only: which message notifications the person's paired phone passed on."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from pydantic import Field

from vero.agent.tools.base import ToolArgs, ToolContext, ToolSpec
from vero.services import phone
from vero.services.clock import user_zone


class PhoneMessagesArgs(ToolArgs):
    hours: int = Field(default=24, ge=1, le=48, description="How far back to look")


async def _phone_messages(ctx: ToolContext, args: PhoneMessagesArgs) -> str:
    with ctx.db.session() as db:
        tz = user_zone(db, ctx.user_id, None) or ZoneInfo("UTC")
        since = datetime.now(UTC) - timedelta(hours=args.hours)
        found = phone.lines(db, ctx.user_id, since, tz)
    if not found:
        return f"No message notifications in the last {args.hours} hours."
    return f"Message notifications, last {args.hours} hours (times in {tz.key}):\n" + "\n".join(
        found
    )


PHONE_MESSAGES = ToolSpec(
    "phone_messages",
    "List who messaged the person on WhatsApp, Instagram, Telegram and other apps lately, "
    "from their phone's notifications: app, sender, how many, when, and the first words if "
    "they switched previews on. Read-only: Vero can't open chats or reply.",
    PhoneMessagesArgs,
    "safe",
    _phone_messages,
    external_content=True,
)
