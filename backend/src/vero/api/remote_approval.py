"""Remote approval: the user's settings (session + CSRF, like every other setting), a
"call me now" button for one waiting approval, and Twilio's callbacks.

The callbacks are POSTs under /api/ without a session or CSRF token, because Twilio can
send neither. They are exempt from CSRF by exact path and checked instead by Twilio's
request signature, the account, the numbers and the call SID bound to the session
(services/remote_approval.py). A request that fails any check gets a bare 403.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from vero.api.deps import current_user, get_db, reauthenticate
from vero.api.schemas import ObjId
from vero.models import User
from vero.security.passwords import MAX_PASSWORD_LENGTH
from vero.services import remote_approval as svc
from vero.services.audit import audit
from vero.services.chat import ConversationNotFoundError, get_owned_conversation

router = APIRouter(prefix="/api", tags=["remote-approval"])
MAX_FORM_BYTES = 16_384
TWIML = "application/xml"


class PinIn(BaseModel):
    pin: str = Field(min_length=svc.PIN_MIN, max_length=svc.PIN_MAX)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    code: str | None = Field(default=None, max_length=64)


class EnabledIn(BaseModel):
    enabled: bool


def _service(request: Request) -> svc.RemoteApprovalService:
    s: svc.RemoteApprovalService = request.app.state.remote_approval
    return s


@router.get("/remote-approval")
def status(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict[str, Any]:
    out = _service(request).status(db, user.id)
    db.commit()
    return out


@router.put("/remote-approval/pin", status_code=204)
def set_pin(
    body: PinIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    """Setting or changing the PIN needs the account password (and 2FA code if on)."""
    reauthenticate(request, db, user, body.password, body.code)
    try:
        _service(request).set_pin(db, user.id, body.pin)
    except svc.RemoteApprovalError as exc:
        raise HTTPException(400, str(exc)) from None
    audit(db, user.id, "remote_approval.pin_set")
    db.commit()


@router.delete("/remote-approval/pin", status_code=204)
def clear_pin(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> None:
    """Removes the PIN and turns remote approval off."""
    _service(request).clear(db, user.id)
    audit(db, user.id, "remote_approval.pin_removed")
    db.commit()


@router.put("/remote-approval", status_code=204)
def set_enabled(
    body: EnabledIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    try:
        _service(request).set_enabled(db, user.id, body.enabled)
    except svc.RemoteApprovalError as exc:
        raise HTTPException(400, str(exc)) from None
    audit(db, user.id, "remote_approval.enabled" if body.enabled else "remote_approval.disabled")
    db.commit()


@router.post("/chats/{cid}/approvals/{aid}/call", status_code=202)
async def call_now(
    cid: ObjId,
    aid: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Ring the user now about one waiting approval in their own chat."""
    try:
        get_owned_conversation(db, user.id, cid)
    except ConversationNotFoundError:
        raise HTTPException(404, "Chat not found") from None
    try:
        sid = await _service(request).start_call(user.id, cid, aid)
    except svc.RemoteApprovalError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"session": sid}


# -- Twilio callbacks -------------------------------------------------------------------------
async def _twilio(request: Request, path: str) -> tuple[str, dict[str, str]]:
    """Session id and form, after the signature check; 403 for anything else."""
    session_id = request.query_params.get("s", "")
    if list(request.query_params.keys()) != ["s"]:
        raise HTTPException(403)
    raw = await request.body()
    if len(raw) > MAX_FORM_BYTES:
        raise HTTPException(413)
    try:
        pairs = parse_qsl(raw.decode(), keep_blank_values=True, strict_parsing=bool(raw))
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(403) from None
    form = dict(pairs)
    if len(form) != len(pairs):  # a repeated field could sign one value and use another
        raise HTTPException(403)
    sig = request.headers.get("x-twilio-signature", "")
    if not _service(request).signature_ok(path, session_id, form, sig):
        raise HTTPException(403)
    return session_id, form


def _twiml(body: str) -> Response:
    return Response(content=body, media_type=TWIML, headers={"Cache-Control": "no-store"})


@router.post(svc.VOICE_PATH.removeprefix("/api"), include_in_schema=False)
async def twilio_voice(request: Request, db: Session = Depends(get_db)) -> Response:
    sid, form = await _twilio(request, svc.VOICE_PATH)
    service = _service(request)
    sess = service.session_for(db, sid, form)
    if sess is None:
        raise HTTPException(403)
    out = service.voice(db, sess)
    db.commit()
    return _twiml(out)


@router.post(svc.PIN_PATH.removeprefix("/api"), include_in_schema=False)
async def twilio_pin(request: Request, db: Session = Depends(get_db)) -> Response:
    sid, form = await _twilio(request, svc.PIN_PATH)
    service = _service(request)
    sess = service.session_for(db, sid, form)
    if sess is None:
        raise HTTPException(403)
    out = service.pin(db, sess, form.get("Digits", ""))
    db.commit()
    return _twiml(out)


@router.post(svc.DECIDE_PATH.removeprefix("/api"), include_in_schema=False)
async def twilio_decide(request: Request, db: Session = Depends(get_db)) -> Response:
    sid, form = await _twilio(request, svc.DECIDE_PATH)
    service = _service(request)
    sess = service.session_for(db, sid, form)
    if sess is None:
        raise HTTPException(403)
    out = service.decide(db, sess, form.get("Digits", ""))
    db.commit()
    return _twiml(out)


@router.post(svc.STATUS_PATH.removeprefix("/api"), include_in_schema=False, status_code=204)
async def twilio_status(request: Request, db: Session = Depends(get_db)) -> None:
    sid, form = await _twilio(request, svc.STATUS_PATH)
    service = _service(request)
    sess = service.session_for(db, sid, form)
    if sess is None:
        raise HTTPException(403)
    if form.get("CallStatus") in ("completed", "busy", "no-answer", "failed", "canceled"):
        service.call_ended(db, sess)
    db.commit()
