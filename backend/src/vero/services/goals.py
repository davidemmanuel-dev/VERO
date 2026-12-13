"""Goals: what the user is working toward.

Check-ins and the suggestions inbox read them to nudge; nothing here acts on the world. A
sensitive goal is listed only for a local model (private check-ins), like sensitive
memories.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vero.models import Goal
from vero.services.audit import audit

MAX_GOALS = 50
MAX_PROGRESS = 100
STATUSES = ("active", "done", "dropped")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class GoalError(ValueError):
    pass


def _date(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not _DATE.match(value):
        raise GoalError("Give the date as YYYY-MM-DD.")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise GoalError("That date doesn't exist.") from None
    return value


def _title(value: str) -> str:
    title = " ".join(value.split())
    if not title:
        raise GoalError("Give the goal a title.")
    return title[:200]


def list_goals(db: Session, user_id: str, *, include_closed: bool = True) -> list[Goal]:
    q = select(Goal).where(Goal.user_id == user_id)
    if not include_closed:
        q = q.where(Goal.status == "active")
    return list(db.scalars(q.order_by(Goal.status != "active", Goal.created_at)))


def owned(db: Session, user_id: str, gid: str) -> Goal | None:
    g = db.get(Goal, gid)
    return g if g is not None and g.user_id == user_id else None


def create_goal(
    db: Session,
    user_id: str,
    title: str,
    *,
    why: str = "",
    target_date: str | None = None,
    sensitive: bool = False,
) -> Goal:
    count = db.scalar(select(func.count()).select_from(Goal).where(Goal.user_id == user_id))
    if int(count or 0) >= MAX_GOALS:
        raise GoalError(f"You can have up to {MAX_GOALS} goals.")
    g = Goal(
        user_id=user_id,
        title=_title(title),
        why=why.strip()[:2000],
        target_date=_date(target_date),
        sensitive=sensitive,
        progress=[],
    )
    db.add(g)
    db.flush()
    audit(db, user_id, "goal.created", goal=g.id, sensitive=sensitive)
    return g


def update_goal(db: Session, g: Goal, changes: dict[str, Any]) -> Goal:
    if "title" in changes and changes["title"] is not None:
        g.title = _title(changes["title"])
    if "why" in changes and changes["why"] is not None:
        g.why = str(changes["why"]).strip()[:2000]
    if "target_date" in changes:
        g.target_date = _date(changes["target_date"])
    if changes.get("status") is not None:
        if changes["status"] not in STATUSES:
            raise GoalError("A goal is active, done or dropped.")
        g.status = changes["status"]
    if changes.get("sensitive") is not None:
        g.sensitive = bool(changes["sensitive"])
    audit(db, g.user_id, "goal.updated", goal=g.id, status=g.status, sensitive=g.sensitive)
    return g


def add_progress(db: Session, g: Goal, text: str, now: datetime | None = None) -> Goal:
    note = " ".join(text.split())[:500]
    if not note:
        raise GoalError("Say what you did.")
    now = now or datetime.now(UTC)
    # A new list, so the JSON column is seen as changed.
    g.progress = [*list(g.progress or []), {"at": now.isoformat(), "text": note}][-MAX_PROGRESS:]
    g.last_progress_at = now
    audit(db, g.user_id, "goal.progress", goal=g.id)
    return g


def delete_goal(db: Session, g: Goal) -> None:
    audit(db, g.user_id, "goal.deleted", goal=g.id)
    db.delete(g)
