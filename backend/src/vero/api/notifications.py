"""Notifications API: the in-app list, browsers subscribed to Web Push, a verified email
address, quiet hours and default channels."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from vero.api.deps import current_user, get_db
from vero.api.schemas import In, ObjId
from vero.models import Notification, PushSubscription, ScheduledTask, TelegramLink, User, Watcher
from vero.notify.service import CHANNELS, NotifyError, NotifyService, one_line, valid_hhmm
from vero.notify.webpush import allowed_endpoint, unb64u
from vero.services.audit import audit

router = APIRouter(prefix="/api/notifications", tags=["notifications"])
MAX_SUBSCRIPTIONS = 10


def _svc(request: Request) -> NotifyService:
    return request.app.state.notify  # type: ignore[no-any-return]


class NotificationOut(BaseModel):
    id: str
    kind: str
    title: str
    body: str
    link: str
    created_at: datetime
    read: bool
    delivered: dict[str, str]


class ListOut(BaseModel):
    items: list[NotificationOut]
    unread: int


class SettingsOut(BaseModel):
    available: list[str]
    channels: list[str]
    quiet_start: str | None
    quiet_end: str | None
    timezone: str
    email: str | None
    email_verified: bool
    telegram_paired: bool
    push_key: str
    browsers: list[dict[str, str]]
    # Urgent calls: the server has a call provider; your confirmed number and choices.
    calls_available: bool = False
    phone: str | None = None
    phone_verified: bool = False
    calls_enabled: bool = False
    call_at_night: bool = False
    call_name: str = ""
    call_details: bool = True
    previews: bool = True


class NeedsOut(BaseModel):
    id: str
    kind: str
    level: str
    title: str
    body: str
    link: str
    created_at: datetime
    call: str | None  # placed | answered | missed | unknown
    can_call_again: bool


class SettingsIn(In):
    channels: list[str] | None = Field(default=None, max_length=3)
    quiet_start: str | None = None
    quiet_end: str | None = None
    timezone: str | None = Field(default=None, max_length=64)
    calls_enabled: bool | None = None
    call_at_night: bool | None = None
    call_name: str | None = Field(default=None, max_length=40)
    call_details: bool | None = None
    previews: bool | None = None


class PhoneIn(In):
    phone: str = Field(min_length=8, max_length=24)


class SubscribeIn(In):
    endpoint: str = Field(max_length=1000)
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)
    label: str = Field(default="", max_length=100)


class UnsubscribeIn(In):
    endpoint: str = Field(max_length=1000)


class EmailIn(In):
    email: str = Field(max_length=254)


class ChannelsIn(In):
    # None: use the user's default channels.
    channels: list[str] | None = Field(default=None, max_length=3)


class CodeIn(In):
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


@router.get("", response_model=ListOut)
def list_notifications(
    user: User = Depends(current_user), db: Session = Depends(get_db)
) -> ListOut:
    rows = list(
        db.scalars(
            select(Notification)
            .where(Notification.user_id == user.id)
            .order_by(Notification.created_at.desc())
            .limit(50)
        )
    )
    unread = db.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
    )
    return ListOut(
        items=[
            NotificationOut(
                id=n.id,
                kind=n.kind,
                title=n.title,
                body=n.body,
                link=n.link,
                created_at=n.created_at,
                read=n.read_at is not None,
                delivered=n.delivered,
            )
            for n in rows
        ],
        unread=int(unread or 0),
    )


@router.post("/read", status_code=204)
def mark_read(user: User = Depends(current_user), db: Session = Depends(get_db)) -> Response:
    db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC))
    )
    db.commit()
    return Response(status_code=204)


def _settings_out(request: Request, db: Session, user: User) -> SettingsOut:
    svc = _svc(request)
    s = svc.prefs(db, user.id)
    subs = db.scalars(select(PushSubscription).where(PushSubscription.user_id == user.id))
    paired = db.scalar(select(TelegramLink.id).where(TelegramLink.user_id == user.id))
    return SettingsOut(
        available=svc.channels_available(),
        channels=list(s.channels or []),
        quiet_start=s.quiet_start,
        quiet_end=s.quiet_end,
        timezone=s.timezone,
        email=s.email,
        email_verified=s.email_verified,
        telegram_paired=paired is not None,
        push_key=svc.vapid.public_key,
        browsers=[{"id": b.id, "label": b.label or "Browser"} for b in subs],
        calls_available=svc.caller.available,
        phone=s.phone,
        phone_verified=s.phone_verified,
        calls_enabled=s.calls_enabled,
        call_at_night=s.call_at_night,
        call_name=s.call_name or "",
        call_details=s.call_details,
        previews=s.previews,
    )


@router.get("/settings", response_model=SettingsOut)
def get_settings(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> SettingsOut:
    out = _settings_out(request, db, user)
    db.commit()
    return out


@router.put("/settings", response_model=SettingsOut)
def put_settings(
    body: SettingsIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> SettingsOut:
    s = _svc(request).prefs(db, user.id)
    fields = body.model_fields_set
    try:
        if body.channels is not None:
            bad = [c for c in body.channels if c not in CHANNELS]
            if bad:
                raise NotifyError(f"Unknown channel: {', '.join(bad)}")
            s.channels = list(dict.fromkeys(body.channels))
        if "quiet_start" in fields or "quiet_end" in fields:
            start, end = valid_hhmm(body.quiet_start), valid_hhmm(body.quiet_end)
            if (start is None) != (end is None):
                raise NotifyError("Give both a start and an end, or neither")
            s.quiet_start, s.quiet_end = start, end
        if body.timezone is not None:
            try:
                ZoneInfo(body.timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise NotifyError("Unknown time zone") from None
            s.timezone = body.timezone
        if body.calls_enabled is not None:
            if body.calls_enabled and not (s.phone and s.phone_verified):
                raise NotifyError("Confirm your number first")
            s.calls_enabled = body.calls_enabled
        if body.call_at_night is not None:
            s.call_at_night = body.call_at_night
        if body.call_details is not None:
            s.call_details = body.call_details
        if body.previews is not None:
            s.previews = body.previews
        if body.call_name is not None:
            s.call_name = one_line(body.call_name, 40)
        if {"calls_enabled", "call_at_night"} & fields:
            audit(db, user.id, "notify.calls_changed", on=s.calls_enabled, night=s.call_at_night)
    except NotifyError as exc:
        raise HTTPException(400, str(exc)) from None
    db.commit()
    return _settings_out(request, db, user)


@router.post("/push", status_code=204)
def subscribe(
    body: SubscribeIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    # Only real browser push services: a made-up endpoint can't make Vero call anything else.
    if not allowed_endpoint(body.endpoint):
        raise HTTPException(400, "Not a known push service")
    try:
        if len(unb64u(body.p256dh)) != 65 or len(unb64u(body.auth)) != 16:
            raise ValueError
    except ValueError:
        raise HTTPException(400, "Bad subscription keys") from None
    existing = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if existing is not None:
        db.delete(existing)  # a browser resubscribing (or moving to another account here)
        db.flush()
    count = db.scalar(
        select(func.count())
        .select_from(PushSubscription)
        .where(PushSubscription.user_id == user.id)
    )
    if (count or 0) >= MAX_SUBSCRIPTIONS:
        raise HTTPException(400, f"At most {MAX_SUBSCRIPTIONS} browsers")
    db.add(
        PushSubscription(
            user_id=user.id,
            endpoint=body.endpoint,
            p256dh=body.p256dh,
            auth=body.auth,
            label=body.label.strip()[:100],
        )
    )
    audit(db, user.id, "notify.push_subscribed")
    db.commit()
    return Response(status_code=204)


@router.post("/push/remove", status_code=204)
def unsubscribe(
    body: UnsubscribeIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    sub = db.scalar(
        select(PushSubscription).where(
            PushSubscription.endpoint == body.endpoint, PushSubscription.user_id == user.id
        )
    )
    if sub is not None:
        db.delete(sub)
        db.commit()
    return Response(status_code=204)


@router.delete("/push/{sid}", status_code=204)
def remove_browser(
    sid: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    sub = db.scalar(
        select(PushSubscription).where(
            PushSubscription.id == sid, PushSubscription.user_id == user.id
        )
    )
    if sub is None:
        raise HTTPException(404, "Not found")
    db.delete(sub)
    db.commit()
    return Response(status_code=204)


@router.post("/email", status_code=204)
async def set_email(
    body: EmailIn, request: Request, user: User = Depends(current_user)
) -> Response:
    try:
        await _svc(request).start_email(user.id, body.email)
    except NotifyError as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(status_code=204)


@router.post("/email/verify", status_code=204)
def verify_email(
    body: CodeIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    try:
        _svc(request).verify_email(db, user.id, body.code)
    except NotifyError as exc:
        db.commit()  # count the attempt
        raise HTTPException(400, str(exc)) from None
    audit(db, user.id, "notify.email_verified")
    db.commit()
    return Response(status_code=204)


@router.get("/needs", response_model=list[NeedsOut])
def needs_you(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[NeedsOut]:
    """Urgent and important alerts, and missed calls, not yet acknowledged."""
    svc = _svc(request)
    calls = svc.can_call(svc.prefs(db, user.id))
    out = [
        NeedsOut(
            id=n.id,
            kind=n.kind,
            level=n.level,
            title=n.title,
            body=n.body,
            link=n.link,
            created_at=n.created_at,
            call=n.call_status,
            can_call_again=calls and not n.delivered.get("recall"),
        )
        for n in svc.needs_you(db, user.id)
    ]
    db.commit()
    return out


@router.post("/{nid}/ack", status_code=204)
def acknowledge(
    nid: ObjId, request: Request, user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:  # fmt: skip
    try:
        _svc(request).ack(db, user.id, nid)
    except NotifyError as exc:
        raise HTTPException(404, str(exc)) from None
    db.commit()
    return Response(status_code=204)


@router.post("/{nid}/call-again", status_code=204)
def call_again(
    nid: ObjId, request: Request, user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:  # fmt: skip
    try:
        _svc(request).call_again(db, user.id, nid)
    except NotifyError as exc:
        raise HTTPException(404 if str(exc) == "Not found" else 400, str(exc)) from None
    audit(db, user.id, "notify.call_again", notification=nid)
    db.commit()
    return Response(status_code=204)


@router.post("/phone", status_code=204)
async def set_phone(
    body: PhoneIn, request: Request, user: User = Depends(current_user)
) -> Response:
    """Calls the number and reads out a code: only a phone you hold can be confirmed."""
    try:
        await _svc(request).start_phone(user.id, body.phone)
    except NotifyError as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(status_code=204)


@router.post("/phone/verify", status_code=204)
def verify_phone(
    body: CodeIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    try:
        _svc(request).verify_phone(db, user.id, body.code)
    except NotifyError as exc:
        db.commit()  # count the attempt
        raise HTTPException(400, str(exc)) from None
    audit(db, user.id, "notify.phone_verified")
    db.commit()
    return Response(status_code=204)


@router.delete("/phone", status_code=204)
def remove_phone(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    _svc(request).forget_phone(db, user.id)
    audit(db, user.id, "notify.phone_removed")
    db.commit()
    return Response(status_code=204)


@router.post("/phone/test", status_code=204)
async def test_call(request: Request, user: User = Depends(current_user)) -> Response:
    try:
        await _svc(request).test_call(user.id)
    except NotifyError as exc:
        raise HTTPException(400, str(exc)) from None
    return Response(status_code=204)


@router.post("/test", status_code=204)
async def send_test(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    svc = _svc(request)
    s = svc.prefs(db, user.id)
    svc.notify(
        db, user.id, "test", "Test notification", "Notifications from Vero work.", "/", s.channels
    )
    db.commit()
    await svc.dispatch_once()
    return Response(status_code=204)


@router.put("/channels/{kind}/{oid}", status_code=204)
def set_channels(
    kind: str,
    oid: str,
    body: ChannelsIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Where a task's runs or a watcher's findings are sent (besides the in-app list)."""
    obj: ScheduledTask | Watcher | None
    if kind == "task":
        obj = db.get(ScheduledTask, oid)
    elif kind == "watcher":
        obj = db.get(Watcher, oid)
    else:
        raise HTTPException(404, "Not found")
    if obj is None or obj.user_id != user.id:
        raise HTTPException(404, "Not found")
    if body.channels is not None and any(c not in CHANNELS for c in body.channels):
        raise HTTPException(400, "Unknown channel")
    obj.notify_channels = None if body.channels is None else list(dict.fromkeys(body.channels))
    db.commit()
    return Response(status_code=204)
