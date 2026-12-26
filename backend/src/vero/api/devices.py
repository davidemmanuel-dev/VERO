"""Vero Helper and Vero Phone: the person's Devices settings, and the devices' own calls.

Settings (/api/devices...) use the session cookie and CSRF token like every other setting.
The helper (/api/helper/...) has no cookie: it sends its device key as a Bearer token.
The phone app (/api/phone/...) works the same way, with a key that opens nothing else.
Their POSTs are exempt from CSRF by exact path (a cross-site page can't read or send
the key), and pairing is rate-limited like sign-in.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from vero.api.deps import client_ip, current_user, enforce_rate, get_db
from vero.models import Device, User
from vero.services import devices as svc
from vero.services import phone
from vero.services.audit import audit

router = APIRouter(prefix="/api", tags=["devices"])
PAIR_PATH = "/api/helper/pair"
PHONE_PAIR_PATH = "/api/phone/pair"
PHONE_MESSAGES_PATH = "/api/phone/messages"
RESULT_PATH = "/api/helper/result"
CSRF_EXEMPT = (PAIR_PATH, RESULT_PATH, PHONE_PAIR_PATH, PHONE_MESSAGES_PATH)
POLL_SECONDS = 20.0


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LaunchItem(Strict):
    name: str = Field(min_length=1, max_length=60)
    target: str = Field(min_length=1, max_length=300)


class DeviceIn(Strict):
    name: str | None = Field(default=None, max_length=60)
    jobs: list[str] | None = Field(default=None, max_length=20)
    paused: bool | None = None
    launch_list: list[LaunchItem] | None = Field(default=None, max_length=svc.MAX_LAUNCH)
    alerts: bool | None = None
    previews: bool | None = None


class CodeIn(Strict):
    kind: Literal["pc", "phone"] = "pc"


class MessageIn(Strict):
    key: str = Field(min_length=1, max_length=200)
    app: str = Field(min_length=1, max_length=100)
    sender: str = Field(default="", max_length=300)
    text: str = Field(default="", max_length=1000)
    at: AwareDatetime


class MessagesIn(Strict):
    messages: list[MessageIn] = Field(max_length=phone.MAX_BATCH)


class PairIn(Strict):
    code: str = Field(min_length=6, max_length=40)
    name: str = Field(min_length=1, max_length=60)


class ResultIn(Strict):
    action_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    ok: bool
    text: str = Field(default="", max_length=svc.MAX_RESULT)


def _bad(exc: svc.DeviceError) -> HTTPException:
    return HTTPException(400, str(exc))


# -- the person's settings ---------------------------------------------------------------
@router.get("/devices")
def list_devices(user: User = Depends(current_user), db: Session = Depends(get_db)) -> Any:
    return {
        "devices": [svc.view(d) for d in svc.list_devices(db, user.id)],
        "jobs": svc.jobs_view(),
        "recent": svc.recent_actions(db, user.id),
    }


@router.post("/devices/pairing-code")
def pairing_code(
    body: CodeIn | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Any:
    try:
        code, expires = svc.new_pairing_code(db, user.id, body.kind if body else "pc")
    except svc.DeviceError as exc:
        raise _bad(exc) from None
    db.commit()
    return {"code": code, "expires_at": expires.isoformat()}


@router.patch("/devices/{device_id}")
def change_device(
    device_id: str,
    body: DeviceIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Any:
    try:
        d = svc.change(
            db,
            user.id,
            device_id,
            name=body.name,
            jobs=body.jobs,
            paused=body.paused,
            alerts=body.alerts,
            previews=body.previews,
            launch_list=(
                [i.model_dump() for i in body.launch_list] if body.launch_list is not None else None
            ),
        )
    except svc.DeviceError as exc:
        raise _bad(exc) from None
    db.commit()
    return svc.view(d)


@router.delete("/devices/{device_id}", status_code=204)
def remove_device(
    device_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> None:
    try:
        svc.remove(db, user.id, device_id)
    except svc.DeviceError as exc:
        raise HTTPException(404, str(exc)) from None
    db.commit()


@router.post("/devices/disconnect-all")
def disconnect_all(user: User = Depends(current_user), db: Session = Depends(get_db)) -> Any:
    n = svc.disconnect_all(db, user.id)
    db.commit()
    return {"removed": n}


# -- the helper --------------------------------------------------------------------------
def _device(db: Session, authorization: str | None, kind: str = "pc") -> Any:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    d = svc.device_for_token(db, token, kind)
    if d is None:
        what = "phone" if kind == "phone" else "PC"
        raise HTTPException(401, f"This {what} isn't paired (or was removed). Pair it again.")
    return d


@router.post("/helper/pair")
def helper_pair(body: PairIn, request: Request, db: Session = Depends(get_db)) -> Any:
    d, token = _pair(body, request, db, "pc")
    return {"device_id": d.id, "name": d.name, "token": token, "jobs": d.jobs}


def _pair(body: PairIn, request: Request, db: Session, kind: str) -> tuple[Device, str]:
    key = f"device-pair:{client_ip(request)}"
    enforce_rate(request, key, message="Too many tries. Wait a few minutes.")
    try:
        d, token = svc.pair(db, body.code, body.name, kind)
    except svc.DeviceError as exc:
        request.app.state.login_limiter.hit(key)
        audit(db, None, "device.pair_failed", ip=client_ip(request))
        db.commit()
        raise HTTPException(403, str(exc)) from None
    db.commit()
    return d, token


def _poll_once(request: Request, authorization: str | None) -> tuple[dict[str, Any], bool]:
    with request.app.state.db.session() as db:
        d = _device(db, authorization)
        a = svc.take_next(db, d)
        out: dict[str, Any] = {"paused": d.paused, "jobs": list(d.jobs), "name": d.name}
        if a is not None:
            out["action"] = {"id": a.id, "job": a.job, "args": a.args}
        db.commit()
        return out, a is not None


@router.get("/helper/poll")
async def helper_poll(
    request: Request,
    authorization: str | None = Header(default=None),
    wait: float = Query(default=POLL_SECONDS, ge=0, le=POLL_SECONDS),
) -> Any:
    """Long poll: answers at once with a job, or after up to `wait` seconds without one
    (the Windows helper asks with wait=0 every few seconds, so its tray stays responsive)."""
    loop = asyncio.get_running_loop()
    end = loop.time() + wait
    while True:
        out, got = _poll_once(request, authorization)
        if got or out["paused"] or loop.time() >= end or await request.is_disconnected():
            return out
        await asyncio.sleep(0.5)


@router.post("/helper/result", status_code=204)
def helper_result(
    body: ResultIn,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
) -> Response:
    d = _device(db, authorization)
    try:
        svc.finish(db, d, body.action_id, body.ok, body.text)
    except svc.DeviceError as exc:
        raise HTTPException(404, str(exc)) from None
    db.commit()
    return Response(status_code=204)


# -- the phone ---------------------------------------------------------------------------
def _phone_view(d: Device) -> dict[str, Any]:
    """What the app needs to know, so it can leave out what Vero wouldn't keep."""
    return {"name": d.name, "paused": d.paused, "previews": d.previews, "apps": phone.APPS}


@router.post("/phone/pair")
def phone_pair(body: PairIn, request: Request, db: Session = Depends(get_db)) -> Any:
    d, token = _pair(body, request, db, "phone")
    return {"token": token, **_phone_view(d)}


@router.post("/phone/messages")
def phone_messages(
    body: MessagesIn,
    request: Request,
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
) -> Any:
    """An empty list is the app saying it is still there."""
    d = _device(db, authorization, "phone")
    items = [phone.Incoming(m.key, m.app, m.sender, m.text, m.at) for m in body.messages]
    kept = phone.receive(db, d, items, request.app.state.notify)
    db.commit()
    return {"kept": kept, **_phone_view(d)}
