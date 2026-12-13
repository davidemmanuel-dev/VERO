"""Chief of staff: goals and the suggestions inbox (Vero proposes, you decide)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vero.api.deps import current_user, get_db
from vero.api.schemas import ObjId
from vero.models import FollowUp, Goal, Suggestion, User
from vero.services import goals as goal_svc
from vero.services import suggestions as sug_svc
from vero.services.audit import audit

router = APIRouter(prefix="/api", tags=["chief"])

Utc = Annotated[datetime, AfterValidator(lambda d: d if d.tzinfo else d.replace(tzinfo=UTC))]


# -- goals ------------------------------------------------------------------------------------
class GoalIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    why: str = Field(default="", max_length=2000)
    target_date: str | None = Field(default=None, max_length=10)
    sensitive: bool = False


class GoalPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    why: str | None = Field(default=None, max_length=2000)
    target_date: str | None = Field(default=None, max_length=10)
    status: Literal["active", "done", "dropped"] | None = None
    sensitive: bool | None = None


class ProgressIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class GoalOut(BaseModel):
    id: str
    title: str
    why: str
    target_date: str | None
    status: str
    sensitive: bool
    progress: list[dict[str, Any]]
    last_progress_at: Utc | None
    created_at: Utc


def _goal(g: Goal) -> GoalOut:
    return GoalOut.model_validate(g, from_attributes=True)


def _owned_goal(db: Session, user: User, gid: str) -> Goal:
    g = goal_svc.owned(db, user.id, gid)
    if g is None:
        raise HTTPException(404, "Goal not found")
    return g


@router.get("/goals", response_model=list[GoalOut])
def goals(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[GoalOut]:
    return [_goal(g) for g in goal_svc.list_goals(db, user.id)]


@router.post("/goals", response_model=GoalOut, status_code=201)
def create_goal(
    body: GoalIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> GoalOut:
    try:
        g = goal_svc.create_goal(
            db,
            user.id,
            body.title,
            why=body.why,
            target_date=body.target_date,
            sensitive=body.sensitive,
        )
    except goal_svc.GoalError as exc:
        raise HTTPException(400, str(exc)) from None
    db.commit()
    return _goal(g)


@router.patch("/goals/{gid}", response_model=GoalOut)
def edit_goal(
    gid: ObjId, body: GoalPatch, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> GoalOut:
    g = _owned_goal(db, user, gid)
    try:
        goal_svc.update_goal(db, g, body.model_dump(exclude_unset=True))
    except goal_svc.GoalError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from None
    db.commit()
    return _goal(g)


@router.post("/goals/{gid}/progress", response_model=GoalOut)
def goal_progress(
    gid: ObjId, body: ProgressIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> GoalOut:
    g = _owned_goal(db, user, gid)
    try:
        goal_svc.add_progress(db, g, body.text)
    except goal_svc.GoalError as exc:
        raise HTTPException(400, str(exc)) from None
    db.commit()
    return _goal(g)


@router.delete("/goals/{gid}", status_code=204)
def delete_goal(
    gid: ObjId, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> None:
    goal_svc.delete_goal(db, _owned_goal(db, user, gid))
    db.commit()


# -- follow-ups -------------------------------------------------------------------------------
MAX_FOLLOW_UPS = 100


class FollowUpIn(BaseModel):
    who: str = Field(min_length=1, max_length=120)
    what: str = Field(min_length=1, max_length=300)
    nudge_after_days: int = Field(default=3, ge=1, le=60)


class FollowUpPatch(BaseModel):
    who: str | None = Field(default=None, min_length=1, max_length=120)
    what: str | None = Field(default=None, min_length=1, max_length=300)
    nudge_after_days: int | None = Field(default=None, ge=1, le=60)
    done: bool | None = None


class FollowUpOut(BaseModel):
    id: str
    who: str
    what: str
    nudge_after_days: int
    done: bool
    created_at: Utc
    done_at: Utc | None


def _fu(f: FollowUp) -> FollowUpOut:
    return FollowUpOut.model_validate(f, from_attributes=True)


def _owned_fu(db: Session, user: User, fid: str) -> FollowUp:
    f = db.get(FollowUp, fid)
    if f is None or f.user_id != user.id:
        raise HTTPException(404, "Follow-up not found")
    return f


def _one_line(s: str) -> str:
    return " ".join(s.split())


@router.get("/follow-ups", response_model=list[FollowUpOut])
def follow_ups(
    user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[FollowUpOut]:
    """Open follow-ups, oldest first, then the last 20 closed ones."""
    rows = db.scalars(
        select(FollowUp)
        .where(FollowUp.user_id == user.id, FollowUp.done.is_(False))
        .order_by(FollowUp.created_at)
    )
    closed = db.scalars(
        select(FollowUp)
        .where(FollowUp.user_id == user.id, FollowUp.done.is_(True))
        .order_by(FollowUp.done_at.desc())
        .limit(20)
    )
    return [_fu(f) for f in [*rows, *closed]]


@router.post("/follow-ups", response_model=FollowUpOut, status_code=201)
def create_follow_up(
    body: FollowUpIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> FollowUpOut:
    who, what = _one_line(body.who), _one_line(body.what)
    if not who or not what:
        raise HTTPException(400, "Say who you're waiting on, and for what.")
    count = db.scalar(
        select(func.count())
        .select_from(FollowUp)
        .where(FollowUp.user_id == user.id, FollowUp.done.is_(False))
    )
    if int(count or 0) >= MAX_FOLLOW_UPS:
        raise HTTPException(400, f"You can have up to {MAX_FOLLOW_UPS} open follow-ups.")
    f = FollowUp(user_id=user.id, who=who, what=what, nudge_after_days=body.nudge_after_days)
    db.add(f)
    db.flush()
    audit(db, user.id, "follow_up.created", follow_up=f.id)
    db.commit()
    return _fu(f)


@router.patch("/follow-ups/{fid}", response_model=FollowUpOut)
def edit_follow_up(
    fid: ObjId,
    body: FollowUpPatch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> FollowUpOut:
    f = _owned_fu(db, user, fid)
    if body.who is not None and _one_line(body.who):
        f.who = _one_line(body.who)
    if body.what is not None and _one_line(body.what):
        f.what = _one_line(body.what)
    if body.nudge_after_days is not None:
        f.nudge_after_days = body.nudge_after_days
    if body.done is not None and body.done != f.done:
        f.done, f.done_at = body.done, (datetime.now(UTC) if body.done else None)
    audit(db, user.id, "follow_up.updated", follow_up=f.id, done=f.done)
    db.commit()
    return _fu(f)


@router.delete("/follow-ups/{fid}", status_code=204)
def delete_follow_up(
    fid: ObjId, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> None:
    f = _owned_fu(db, user, fid)
    audit(db, user.id, "follow_up.deleted", follow_up=f.id)
    db.delete(f)
    db.commit()


# -- suggestions ------------------------------------------------------------------------------
class SuggestionOut(BaseModel):
    id: str
    kind: str
    title: str
    body: str
    action: dict[str, Any] | None
    sensitive: bool
    created_at: Utc


def _sug(s: Suggestion) -> SuggestionOut:
    return SuggestionOut.model_validate(s, from_attributes=True)


def _owned_sug(db: Session, user: User, sid: str) -> Suggestion:
    s = sug_svc.owned(db, user.id, sid)
    if s is None:
        raise HTTPException(404, "Suggestion not found")
    return s


@router.get("/suggestions", response_model=list[SuggestionOut])
def suggestions(
    user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[SuggestionOut]:
    """New suggestions, after looking for any that are due now."""
    sug_svc.refresh(db, user.id)
    db.commit()
    return [_sug(s) for s in sug_svc.list_new(db, user.id)]


class MuteIn(BaseModel):
    muted: bool


@router.get("/suggestions/kinds")
def suggestion_kinds(
    user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    """Each kind of suggestion: muted or not, and how often you took them."""
    return sug_svc.kind_stats(db, user.id)


@router.put("/suggestions/kinds/{kind}")
def mute_kind(
    kind: str, body: MuteIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[dict[str, Any]]:
    try:
        sug_svc.set_muted(db, user.id, kind, body.muted)
    except sug_svc.SuggestionError as exc:
        raise HTTPException(400, str(exc)) from None
    db.commit()
    return sug_svc.kind_stats(db, user.id)


@router.post("/suggestions/{sid}/accept")
def accept_suggestion(
    sid: ObjId, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict[str, Any]:
    s = _owned_sug(db, user, sid)
    try:
        result = sug_svc.accept(db, s)
    except sug_svc.SuggestionError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from None
    db.commit()
    return result


@router.post("/suggestions/{sid}/dismiss", status_code=204)
def dismiss_suggestion(
    sid: ObjId, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> None:
    try:
        sug_svc.dismiss(db, _owned_sug(db, user, sid))
    except sug_svc.SuggestionError as exc:
        raise HTTPException(400, str(exc)) from None
    db.commit()
