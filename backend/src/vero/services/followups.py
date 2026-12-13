"""Noticing replies to follow-ups ("waiting on Ada for the contract").

When a follow-up has the person's email address, Vero asks Gmail whether any message from
that address arrived after the user started waiting. Only the count is used: no message is
opened, so nothing they wrote reaches a model, and nothing is sent. The user is then
offered to mark the follow-up done in the suggestions inbox; Vero never closes it itself.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from vero.config import Settings
from vero.db import Database
from vero.models import FollowUp, utcnow
from vero.services.audit import audit

log = logging.getLogger(__name__)

# Strict on purpose: the address goes into a Gmail search, so no spaces, quotes or brackets.
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}$")
MAX_CHECK = 25  # follow-ups checked per run


def valid_email(email: str) -> bool:
    return len(email) <= 200 and EMAIL_RE.fullmatch(email) is not None


def gmail_connected(db: Any, user_id: str) -> bool:
    from vero.integrations.google import get_account, services_of

    acct = get_account(db, user_id)
    return acct is not None and "email" in services_of(list(acct.scopes or []))


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


async def check_replies(
    database: Database,
    settings: Settings,
    user_id: str,
    *,
    transport: Any = None,
    notifier: Any = None,
) -> int | None:
    """Mark open follow-ups whose person has emailed since. Returns how many were found,
    or None when Gmail isn't connected or can't be read."""
    from vero.integrations.google import GMAIL, Google
    from vero.security.crypto import load_secret_box
    from vero.services.tasks import fire_event

    with database.session() as db:
        todo = [
            (f.id, f.email, _aware(f.created_at))
            for f in db.scalars(
                select(FollowUp)
                .where(
                    FollowUp.user_id == user_id,
                    FollowUp.done.is_(False),
                    FollowUp.replied_at.is_(None),
                    FollowUp.email.is_not(None),
                )
                .order_by(FollowUp.created_at)
                .limit(MAX_CHECK)
            )
            if f.email and valid_email(f.email)
        ]
    if not todo:
        return 0
    found: list[str] = []
    try:
        google = Google(database, settings, load_secret_box(settings), user_id, transport=transport)
        for fid, email, since in todo:
            got = await google.call(
                "email", "GET", f"{GMAIL}/messages",
                params={"q": f"from:{email} after:{int(since.timestamp())}", "maxResults": 1},
            )  # fmt: skip
            if got.get("messages"):
                found.append(fid)
    except Exception as exc:  # not connected, no Gmail scope, offline
        log.info("follow-up reply check skipped: %s", type(exc).__name__)
        if not found:
            return None
    if found:
        with database.session() as db:
            for f in db.scalars(select(FollowUp).where(FollowUp.id.in_(found))):
                if f.user_id == user_id and f.replied_at is None:
                    f.replied_at = utcnow()
                    audit(db, user_id, "follow_up.replied", follow_up=f.id)
                    fire_event(db, user_id, "reply", f.id)  # a "when they reply" task
                    if f.urgent and notifier is not None:  # told at once (and a call)
                        notifier.follow_up_replied(db, f)
            db.commit()
    return len(found)
