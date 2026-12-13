"""The suggestions inbox: Vero proposes, the user decides.

Suggestions come from fixed rules over the user's own data (no model, nothing sent
anywhere): a reminder that is days overdue, a goal with no progress for a week, a goal
whose date is close, actions that have waited a day for approval, a follow-up that has
gone quiet or been answered. Each has a `key`, so the same suggestion is never made twice.

Accepting one does only a small, local, reversible thing: add a to-do, move a reminder
to the next day, or mark a follow-up done. "open" suggestions only point the app at a
panel. Nothing is sent, deleted or paid for from here.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from vero.models import FollowUp, Goal, PendingAction, Suggestion, Todo
from vero.services.audit import audit

MAX_NEW = 20
STALE_GOAL_DAYS = 7
GOAL_DUE_DAYS = 7
OVERDUE_AFTER = timedelta(days=1)
PANELS = ("tasks", "goals")
# What each rule is about, for the "stop suggesting these" list.
KINDS = {
    "overdue": "Overdue reminders",
    "goal_quiet": "Goals with no progress for a week",
    "goal_due": "Goals whose date is close",
    "approvals": "Actions waiting a day for approval",
    "waiting": "Follow-ups with no reply",
    "replied": "Replies to your follow-ups",
}


class SuggestionError(ValueError):
    pass


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _q(title: str, n: int = 80) -> str:
    t = " ".join(title.split())
    return "“" + (t if len(t) <= n else t[: n - 1] + "…") + "”"


def _days(n: int) -> str:
    return "1 day" if n == 1 else f"{n} days"


def _candidates(db: Session, user_id: str, now: datetime) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    overdue = db.scalars(
        select(Todo)
        .where(
            Todo.user_id == user_id,
            Todo.done.is_(False),
            Todo.remind_at.is_not(None),
            Todo.remind_at < now - OVERDUE_AFTER,
        )
        .order_by(Todo.remind_at)
    )
    for t in overdue:
        due = _aware(t.remind_at)
        assert due is not None
        late = (now - due).days
        out.append(
            {
                "kind": "overdue",
                "key": f"overdue:{t.id}:{due.date().isoformat()}",
                "title": f"{_q(t.title)} is {_days(late)} overdue",
                "body": "Move the reminder to tomorrow? Or dismiss this if you'll deal with it.",
                "action": {"type": "snooze_todo", "todo_id": t.id},
                "sensitive": False,
            }
        )

    goals = db.scalars(select(Goal).where(Goal.user_id == user_id, Goal.status == "active"))
    week = now.isocalendar()
    for g in goals:
        last = _aware(g.last_progress_at) or _aware(g.created_at) or now
        quiet = (now - last).days
        if quiet >= STALE_GOAL_DAYS:
            out.append(
                {
                    "kind": "goal_quiet",
                    "key": f"goal-quiet:{g.id}:{week.year}-{week.week}",
                    "title": f"No progress on {_q(g.title)} for {_days(quiet)}",
                    "body": "Add a small next step to your to-dos?",
                    "action": {"type": "add_todo", "title": f"Next step for: {g.title}"[:300]},
                    "sensitive": g.sensitive,
                }
            )
        if g.target_date:
            try:
                left = (date.fromisoformat(g.target_date) - now.date()).days
            except ValueError:
                continue
            if 0 <= left <= GOAL_DUE_DAYS:
                when = "today" if left == 0 else f"in {_days(left)}"
                out.append(
                    {
                        "kind": "goal_due",
                        "key": f"goal-due:{g.id}:{g.target_date}",
                        "title": f"{_q(g.title)} is due {when}",
                        "body": "Check in on it: mark it done, or move the date.",
                        "action": {"type": "open", "panel": "goals"},
                        "sensitive": g.sensitive,
                    }
                )

    for f in db.scalars(
        select(FollowUp)
        .where(FollowUp.user_id == user_id, FollowUp.done.is_(False))
        .order_by(FollowUp.created_at)
    ):
        if f.replied_at is not None:
            out.append(
                {
                    "kind": "replied",
                    "key": f"replied:{f.id}",
                    "title": f"{f.who} emailed you since you started waiting on {_q(f.what)}",
                    "body": "Vero only checked that an email from them arrived; it didn't read "
                    "it. If that settles it, mark the follow-up done.",
                    "action": {"type": "close_follow_up", "follow_up_id": f.id},
                    "sensitive": False,
                }
            )
        # A reply restarts the clock: still nothing settled N days after it, nudge again.
        since = _aware(f.replied_at) or _aware(f.created_at) or now
        quiet = (now - since).days
        if quiet >= max(1, f.nudge_after_days):
            out.append(
                {
                    "kind": "waiting",
                    "key": f"waiting:{f.id}:{week.year}-{week.week}",
                    "title": f"Still waiting on {f.who}: {_q(f.what)} ({_days(quiet)})",
                    "body": "Add a to-do to follow up? Vero won't contact anyone for you.",
                    "action": {
                        "type": "add_todo",
                        "title": f"Follow up with {f.who} about {f.what}"[:300],
                    },
                    "sensitive": False,
                }
            )

    waiting = int(
        db.scalar(
            select(func.count())
            .select_from(PendingAction)
            .where(
                PendingAction.user_id == user_id,
                PendingAction.status == "pending",
                PendingAction.created_at < now - timedelta(days=1),
            )
        )
        or 0
    )
    if waiting:
        noun = "action has" if waiting == 1 else "actions have"
        out.append(
            {
                "kind": "approvals",
                "key": f"approvals:{now.date().isoformat()}",
                "title": f"{waiting} {noun} waited over a day for your approval",
                "body": "Approve or deny them in Scheduled tasks.",
                "action": {"type": "open", "panel": "tasks"},
                "sensitive": False,
            }
        )
    return out


def refresh(db: Session, user_id: str, now: datetime | None = None) -> int:
    """Add any new suggestions; returns how many were added."""
    now = now or datetime.now(UTC)
    new = int(
        db.scalar(
            select(func.count())
            .select_from(Suggestion)
            .where(Suggestion.user_id == user_id, Suggestion.status == "new")
        )
        or 0
    )
    known = set(db.scalars(select(Suggestion.key).where(Suggestion.user_id == user_id)))
    muted = muted_kinds(db, user_id)
    added = 0
    for c in _candidates(db, user_id, now):
        if new + added >= MAX_NEW:
            break
        if c["key"] in known or c["kind"] in muted:
            continue
        try:
            with db.begin_nested():
                db.add(Suggestion(user_id=user_id, **c))
        except IntegrityError:  # made at the same moment elsewhere
            continue
        known.add(c["key"])
        added += 1
    return added


def muted_kinds(db: Session, user_id: str) -> set[str]:
    return set(
        db.scalars(
            select(Suggestion.kind).where(
                Suggestion.user_id == user_id, Suggestion.status == "muted"
            )
        )
    )


def kind_stats(db: Session, user_id: str) -> list[dict[str, Any]]:
    """Each kind: whether it is muted, and how often its suggestions were taken."""
    rows = db.execute(
        select(Suggestion.kind, Suggestion.status, func.count())
        .where(Suggestion.user_id == user_id)
        .group_by(Suggestion.kind, Suggestion.status)
    ).all()
    counts: dict[tuple[str, str], int] = {(k, s): int(n) for k, s, n in rows}
    return [
        {
            "kind": kind,
            "label": label,
            "muted": counts.get((kind, "muted"), 0) > 0,
            "accepted": counts.get((kind, "accepted"), 0),
            "dismissed": counts.get((kind, "dismissed"), 0),
        }
        for kind, label in KINDS.items()
    ]


def set_muted(db: Session, user_id: str, kind: str, muted: bool) -> None:
    """Stop (or restart) one kind of suggestion. Muting also clears its waiting ones."""
    if kind not in KINDS:
        raise SuggestionError("No such kind of suggestion.")
    now = datetime.now(UTC)
    marker = db.scalar(
        select(Suggestion).where(Suggestion.user_id == user_id, Suggestion.key == f"mute:{kind}")
    )
    if muted:
        if marker is None:
            db.add(
                Suggestion(
                    user_id=user_id,
                    key=f"mute:{kind}",
                    kind=kind,
                    title=KINDS[kind],
                    status="muted",
                    decided_at=now,
                )
            )
        else:
            marker.status, marker.decided_at = "muted", now
        for s in db.scalars(
            select(Suggestion).where(
                Suggestion.user_id == user_id, Suggestion.kind == kind, Suggestion.status == "new"
            )
        ):
            s.status, s.decided_at = "dismissed", now
    elif marker is not None:
        marker.status = "off"
    audit(db, user_id, "suggestion.muted" if muted else "suggestion.unmuted", kind=kind)


def list_new(db: Session, user_id: str, *, include_sensitive: bool = True) -> list[Suggestion]:
    q = select(Suggestion).where(Suggestion.user_id == user_id, Suggestion.status == "new")
    if not include_sensitive:
        q = q.where(Suggestion.sensitive.is_(False))
    return list(db.scalars(q.order_by(Suggestion.created_at.desc())))


def owned(db: Session, user_id: str, sid: str) -> Suggestion | None:
    s = db.get(Suggestion, sid)
    return s if s is not None and s.user_id == user_id else None


def dismiss(db: Session, s: Suggestion) -> Suggestion:
    if s.status != "new":
        raise SuggestionError("That suggestion was already handled.")
    s.status, s.decided_at = "dismissed", datetime.now(UTC)
    audit(db, s.user_id, "suggestion.dismissed", suggestion=s.id)
    return s


def accept(db: Session, s: Suggestion, now: datetime | None = None) -> dict[str, Any]:
    """Do the suggestion's one local step. Returns what happened, for the app."""
    if s.status != "new":
        raise SuggestionError("That suggestion was already handled.")
    now = now or datetime.now(UTC)
    action = dict(s.action or {})
    kind = action.get("type")
    result: dict[str, Any] = {"type": kind}
    if kind == "add_todo":
        title = " ".join(str(action.get("title") or "").split())[:300]
        if not title:
            raise SuggestionError("That suggestion has nothing to add.")
        todo = Todo(user_id=s.user_id, title=title)
        db.add(todo)
        db.flush()
        result["todo_id"] = todo.id
    elif kind == "snooze_todo":
        found = db.get(Todo, str(action.get("todo_id") or ""))
        due = _aware(found.remind_at) if found is not None else None
        if found is None or found.user_id != s.user_id or found.done or due is None:
            # Done or deleted since: nothing to move, so the suggestion just goes.
            s.status, s.decided_at = "dismissed", now
            audit(db, s.user_id, "suggestion.dismissed", suggestion=s.id, reason="gone")
            return {"type": kind, "gone": True}
        # The next day at the same time of day, after now.
        days = max(1, math.ceil((now - due) / timedelta(days=1)))
        found.remind_at, found.reminded_at = due + timedelta(days=days), None
        result["todo_id"] = found.id
        result["remind_at"] = found.remind_at.isoformat()
    elif kind == "close_follow_up":
        fu = db.get(FollowUp, str(action.get("follow_up_id") or ""))
        if fu is None or fu.user_id != s.user_id or fu.done:
            s.status, s.decided_at = "dismissed", now
            audit(db, s.user_id, "suggestion.dismissed", suggestion=s.id, reason="gone")
            return {"type": kind, "gone": True}
        fu.done, fu.done_at = True, now
        if fu.replied_at is None:
            from vero.services.tasks import disarm

            disarm(db, s.user_id, "reply", fu.id)
        result["follow_up_id"] = fu.id
    elif kind == "open":
        panel = action.get("panel")
        result["panel"] = panel if panel in PANELS else None
    else:
        raise SuggestionError("That suggestion has no step to take.")
    s.status, s.decided_at = "accepted", now
    audit(db, s.user_id, "suggestion.accepted", suggestion=s.id, step=kind)
    return result
