"""Vero Helper: PCs the person paired, and the jobs Vero sends them.

Safety model (docs/helper.md):
- Pairing needs a one-time code from the person's own Settings, valid for 10 minutes.
  The helper then gets its own random key; only its sha256 is stored. Removing a device
  (or "Disconnect all") cancels the key at once.
- Only the jobs in JOBS exist, and each is off until the person switches it on for that
  PC ("notify" starts on). The server refuses any other job; the helper refuses it too.
- A job is queued only by a tool call the person approved (agent/tools/devices.py).
  Nothing queued waits around: if the PC doesn't take it within ACTION_TTL it expires,
  so a PC that comes back online later never runs an old request.
- Every pairing, change, job and result is written to the audit log.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from vero.db import Database
from vero.models import Device, DeviceAction, DevicePairing
from vero.services.audit import audit
from vero.services.phone import forget_texts


@dataclass(frozen=True)
class Job:
    name: str
    label: str
    default_on: bool


JOBS: dict[str, Job] = {
    j.name: j
    for j in (
        Job("notify", "Show a message", True),
        Job("open", "Open an app or website from your list", False),
        Job("files", "Read and save files in the Vero folder", False),
        Job("screenshot", "Take a screenshot into the Vero folder", False),
        Job("lock", "Lock the PC", False),
        Job("media", "Music and volume", False),
    )
}
DEFAULT_JOBS = [j.name for j in JOBS.values() if j.default_on]

PAIR_TTL = timedelta(minutes=10)
ACTION_TTL = timedelta(seconds=60)  # a job nobody picked up by then never runs
PREFIX = {"pc": "vh_", "phone": "vp_"}  # of a device's key
MAX_DEVICES = 10
MAX_LAUNCH = 30
MAX_RESULT = 200_000
NAME_RE = re.compile(r"^[\w .'()-]{1,60}$")
# What "open" may start: an https website, or an app name / path chosen by the person.
_URL_RE = re.compile(r"^https://[^\s\"'<>]{3,300}$")
_APP_RE = re.compile(r"^[^\x00-\x1f\"<>|*?]{1,260}$")


class DeviceError(Exception):
    """Safe to show to the person or the model."""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not NAME_RE.fullmatch(name):
        raise DeviceError("Use a short name: letters, digits, spaces and . ' ( ) -")
    return name


def clean_launch_list(items: list[dict[str, str]]) -> list[dict[str, str]]:
    if len(items) > MAX_LAUNCH:
        raise DeviceError(f"At most {MAX_LAUNCH} apps and websites.")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        name = clean_name(str(item.get("name", "")))
        target = str(item.get("target", "")).strip()
        if target.lower().startswith(("http:", "https:")):
            if not _URL_RE.fullmatch(target):
                raise DeviceError(f"{name}: websites must start with https://")
        elif not _APP_RE.fullmatch(target) or target.lower().startswith(
            ("file:", "javascript:", "data:", "\\\\")
        ):
            raise DeviceError(f"{name}: give an app name (like notepad) or its full path.")
        if name.lower() in seen:
            raise DeviceError(f"{name} is in the list twice.")
        seen.add(name.lower())
        out.append({"name": name, "target": target})
    return out


# -- pairing ----------------------------------------------------------------------------
def new_pairing_code(db: Session, user_id: str, kind: str = "pc") -> tuple[str, datetime]:
    """A fresh code; any older unused code of this person stops working."""
    if len(list(db.scalars(select(Device.id).where(Device.user_id == user_id)))) >= MAX_DEVICES:
        raise DeviceError(f"You can pair at most {MAX_DEVICES} devices. Remove one first.")
    db.execute(delete(DevicePairing).where(DevicePairing.user_id == user_id))
    # 12 characters from an alphabet without look-alikes, shown as XXXX-XXXX-XXXX.
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(12))
    code = f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"
    expires = datetime.now(UTC) + PAIR_TTL
    db.add(
        DevicePairing(
            user_id=user_id, code_hash=_sha(_norm_code(code)), kind=kind, expires_at=expires
        )
    )
    audit(db, user_id, "device.pair_code", kind=kind)
    return code, expires


def _norm_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", code.upper())


def pair(db: Session, code: str, name: str, kind: str = "pc") -> tuple[Device, str]:
    """Trades a valid code for a device and its key. Raises DeviceError."""
    name = clean_name(name)
    p = db.scalar(select(DevicePairing).where(DevicePairing.code_hash == _sha(_norm_code(code))))
    if p is None or p.kind != kind or _aware(p.expires_at) <= datetime.now(UTC):
        raise DeviceError("That code is wrong or has expired. Make a new one in Vero's Settings.")
    db.delete(p)  # single use
    token = PREFIX[kind] + secrets.token_urlsafe(32)
    device = Device(
        user_id=p.user_id,
        name=name,
        token_hash=_sha(token),
        kind=kind,
        jobs=list(DEFAULT_JOBS) if kind == "pc" else [],
        launch_list=[],
        last_seen_at=datetime.now(UTC),
    )
    db.add(device)
    db.flush()
    audit(db, p.user_id, "device.paired", device=device.id, name=name, kind=kind)
    return device, token


def device_for_token(db: Session, token: str | None, kind: str = "pc") -> Device | None:
    if not token or not token.startswith(PREFIX[kind]) or len(token) > 100:
        return None
    d = db.scalar(select(Device).where(Device.token_hash == _sha(token)))
    if d is None or d.kind != kind or not hmac.compare_digest(d.token_hash, _sha(token)):
        return None
    return d


# -- the person's view -----------------------------------------------------------------
def view(d: Device) -> dict[str, Any]:
    seen = _aware(d.last_seen_at) if d.last_seen_at else None
    online = seen is not None and datetime.now(UTC) - seen < timedelta(seconds=90)
    return {
        "id": d.id,
        "name": d.name,
        "kind": d.kind,
        "alerts": d.alerts,
        "previews": d.previews,
        "jobs": [j for j in d.jobs if j in JOBS],
        "launch_list": d.launch_list,
        "paused": d.paused,
        "online": online,
        "last_seen_at": seen.isoformat() if seen else None,
        "created_at": _aware(d.created_at).isoformat(),
    }


def jobs_view() -> list[dict[str, Any]]:
    return [{"name": j.name, "label": j.label, "default_on": j.default_on} for j in JOBS.values()]


def owned(db: Session, user_id: str, device_id: str) -> Device:
    d = db.get(Device, device_id)
    if d is None or d.user_id != user_id:
        raise DeviceError("No such device.")
    return d


def list_devices(db: Session, user_id: str) -> list[Device]:
    return list(
        db.scalars(select(Device).where(Device.user_id == user_id).order_by(Device.created_at))
    )


def change(
    db: Session,
    user_id: str,
    device_id: str,
    *,
    name: str | None = None,
    jobs: list[str] | None = None,
    paused: bool | None = None,
    launch_list: list[dict[str, str]] | None = None,
    alerts: bool | None = None,
    previews: bool | None = None,
) -> Device:
    d = owned(db, user_id, device_id)
    if d.kind == "phone" and (jobs is not None or launch_list is not None):
        raise DeviceError("Vero can't ask a phone to do anything.")
    if d.kind != "phone" and (alerts is not None or previews is not None):
        raise DeviceError("Only phones have message alerts.")
    changed: dict[str, Any] = {}
    if name is not None:
        d.name = clean_name(name)
        changed["name"] = d.name
    if jobs is not None:
        unknown = [j for j in jobs if j not in JOBS]
        if unknown:
            raise DeviceError(f"Unknown job: {', '.join(unknown)}")
        d.jobs = [j for j in JOBS if j in jobs]  # stable order, no repeats
        changed["jobs"] = d.jobs
    if paused is not None:
        d.paused = paused
        changed["paused"] = paused
    if launch_list is not None:
        d.launch_list = clean_launch_list(launch_list)
        changed["launch_list"] = [i["name"] for i in d.launch_list]
    if alerts is not None:
        d.alerts = changed["alerts"] = alerts
    if previews is not None:
        d.previews = changed["previews"] = previews
        if not previews:
            forget_texts(db, d.id)
    if paused or jobs is not None:
        _expire_queued(db, d.id)  # nothing switched off runs afterwards
    audit(db, user_id, "device.changed", device=d.id, **changed)
    return d


def remove(db: Session, user_id: str, device_id: str) -> None:
    d = owned(db, user_id, device_id)
    db.delete(d)
    audit(db, user_id, "device.removed", device=device_id, name=d.name)


def disconnect_all(db: Session, user_id: str) -> int:
    devices = list_devices(db, user_id)
    for d in devices:
        db.delete(d)
    db.execute(delete(DevicePairing).where(DevicePairing.user_id == user_id))
    audit(db, user_id, "device.disconnect_all", count=len(devices))
    return len(devices)


def recent_actions(db: Session, user_id: str, limit: int = 30) -> list[dict[str, Any]]:
    rows = db.execute(
        select(DeviceAction, Device.name)
        .join(Device, Device.id == DeviceAction.device_id)
        .where(DeviceAction.user_id == user_id)
        .order_by(DeviceAction.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": a.id,
            "device": name,
            "job": a.job,
            "status": a.status,
            "created_at": _aware(a.created_at).isoformat(),
        }
        for a, name in rows
    ]


# -- jobs --------------------------------------------------------------------------------
def usable(db: Session, user_id: str, job: str) -> list[Device]:
    """This person's PCs that may run `job` now (not paused, job switched on)."""
    return [d for d in list_devices(db, user_id) if not d.paused and job in d.jobs]


def pick(db: Session, user_id: str, job: str, device_name: str | None) -> Device:
    devices = usable(db, user_id, job)
    label = JOBS[job].label.lower()
    if not devices:
        raise DeviceError(
            f"No paired PC allows '{label}' right now. The person can switch it on in "
            "Settings → Devices."
        )
    if device_name:
        wanted = device_name.strip().lower()
        for d in devices:
            if d.name.lower() == wanted:
                return d
        names = ", ".join(d.name for d in devices)
        raise DeviceError(f"No PC called '{device_name}' allows that. PCs that do: {names}.")
    if len(devices) > 1:
        names = ", ".join(d.name for d in devices)
        raise DeviceError(f"Say which PC: {names}.")
    return devices[0]


def queue(db: Session, device: Device, job: str, args: dict[str, Any]) -> DeviceAction:
    if job not in JOBS or job not in device.jobs or device.paused:
        raise DeviceError("That job isn't switched on for this PC.")
    a = DeviceAction(user_id=device.user_id, device_id=device.id, job=job, args=args)
    db.add(a)
    db.flush()
    audit(db, device.user_id, "device.job_queued", device=device.id, job=job, job_id=a.id)
    return a


def _expire_queued(db: Session, device_id: str) -> None:
    db.execute(
        update(DeviceAction)
        .where(DeviceAction.device_id == device_id, DeviceAction.status == "queued")
        .values(status="expired", finished_at=datetime.now(UTC))
    )


def take_next(db: Session, device: Device) -> DeviceAction | None:
    """The helper asks for work. Marks the device seen; hands out one fresh queued job."""
    now = datetime.now(UTC)
    device.last_seen_at = now
    if device.paused:
        return None
    stale = now - ACTION_TTL
    db.execute(
        update(DeviceAction)
        .where(
            DeviceAction.device_id == device.id,
            DeviceAction.status == "queued",
            DeviceAction.created_at < stale,
        )
        .values(status="expired", finished_at=now)
    )
    a = db.scalar(
        select(DeviceAction)
        .where(DeviceAction.device_id == device.id, DeviceAction.status == "queued")
        .order_by(DeviceAction.created_at)
        .limit(1)
    )
    if a is None:
        return None
    if a.job not in device.jobs:  # switched off after it was queued
        a.status, a.finished_at = "expired", now
        return None
    a.status = "sent"
    return a


def finish(db: Session, device: Device, action_id: str, ok: bool, text: str) -> None:
    a = db.get(DeviceAction, action_id)
    if a is None or a.device_id != device.id or a.status != "sent":
        raise DeviceError("No such job.")
    a.status = "done" if ok else "failed"
    a.result = text[:MAX_RESULT]
    a.finished_at = datetime.now(UTC)
    device.last_seen_at = a.finished_at
    audit(db, device.user_id, "device.job_" + a.status, device=device.id, job=a.job, job_id=a.id)


async def wait_for(
    db: Database, action_id: str, limit: float | None = None, interval: float = 0.4
) -> DeviceAction:
    """Waits until the helper reports back, or the job expires."""
    limit = ACTION_TTL.total_seconds() + 30 if limit is None else limit
    loop = asyncio.get_running_loop()
    end = loop.time() + limit
    while True:
        with db.session() as s:
            a = s.get(DeviceAction, action_id)
            if a is None:
                raise DeviceError("The PC was removed.")
            if a.status in ("done", "failed", "expired"):
                s.expunge(a)
                return a
            if loop.time() >= end:
                a.status, a.finished_at = "expired", datetime.now(UTC)
                s.commit()
                s.expunge(a)
                return a
        await asyncio.sleep(interval)


# -- a nudge on the person's phone when a PC job waits for their OK --------------------
NUDGE_AFTER = 15.0
_JOB_WORDS = {
    "pc_notify": "show a message",
    "pc_media": "change the music or volume",
    "pc_open": "open an app or website",
    "pc_lock": "lock a PC",
    "pc_screenshot": "take a screenshot",
    "pc_files_list": "look in your Vero folder",
    "pc_files_read": "read a file in your Vero folder",
    "pc_files_write": "save a file in your Vero folder",
}


class ApprovalNudger:
    """Broker listener: if a PC job is still waiting after NUDGE_AFTER seconds, sends a
    notification (push, email or Telegram, as the person chose) that opens the chat with
    the Approve / Deny card. The words are Vero's own, never the model's."""

    def __init__(self, db: Database, notify: Any, after: float = NUDGE_AFTER) -> None:
        self.db = db
        self.notify = notify
        self.after = after
        self._tasks: set[asyncio.Task[None]] = set()

    def on_pending(self, p: Any) -> None:
        if p.tool not in _JOB_WORDS:
            return
        task = asyncio.get_running_loop().create_task(self._later(p))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _later(self, p: Any) -> None:
        try:
            await asyncio.wait_for(asyncio.shield(p.future), timeout=self.after)
            return  # decided in time
        except TimeoutError:
            pass
        with self.db.session() as db:
            self.notify.notify(
                db,
                p.user_id,
                "approval",
                "Vero is waiting for your OK",
                f"It wants to {_JOB_WORDS[p.tool]} on your PC. Open Vero to approve or deny.",
                link=f"/?chat={p.conversation_id}",
            )
            db.commit()
