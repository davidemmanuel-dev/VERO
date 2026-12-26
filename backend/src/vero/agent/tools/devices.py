"""Vero Helper tools: jobs on the person's own PCs (services/devices.py).

A tool is offered only when one of the person's paired PCs has that job switched on and
isn't paused. Every call goes through the normal approval path first: "Show a message"
and "Music and volume" ask like any change (and can be "Always allow"ed); opening apps,
files, screenshots and locking ask every time and are never allowed without a click.
Only after that is a job queued; the server checks the PC and the job again, and the
helper checks once more on the PC (its own job switches and the Vero folder).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import Field, field_validator

from vero.agent.tools.base import ToolArgs, ToolContext, ToolError, ToolSpec
from vero.services import devices as svc

DeviceName = Field(
    default=None,
    max_length=60,
    description="Which PC, by the name shown in Settings → Devices. Needed only if several.",
)
# Folder paths the helper accepts: relative to the Vero folder, no "..", no drive or
# share, no alternate data streams, nothing that looks like a key or password store.
_BAD_PATH = re.compile(r"[\x00-\x1f:*?\"<>|]")
_SECRET = re.compile(
    r"(^|[\\/])(\.env[^\\/]*|.*\.(pem|key|pfx|p12|kdbx|ovpn|ppk)|id_(rsa|ed25519|ecdsa)[^\\/]*"
    r"|.*(password|passwd|secret|credential)[^\\/]*)$",
    re.IGNORECASE,
)


def check_path(path: str, *, allow_root: bool = False) -> str:
    p = path.strip().replace("\\", "/").strip("/")
    if p in ("", "."):
        if allow_root:
            return ""
        raise ToolError("Give a file name inside the Vero folder.")
    if _BAD_PATH.search(p) or p.startswith("~") or any(part in ("..", "") for part in p.split("/")):
        raise ToolError("Use a simple path inside the Vero folder (no .., drive letters or : ).")
    if _SECRET.search(p):
        raise ToolError("Vero doesn't open files that look like passwords or keys.")
    return p


class NotifyArgs(ToolArgs):
    message: str = Field(min_length=1, max_length=300)
    title: str = Field(default="Vero", max_length=60)
    device: str | None = DeviceName


class MediaArgs(ToolArgs):
    action: Literal["play_pause", "next", "previous", "volume_up", "volume_down", "mute"]
    device: str | None = DeviceName


class OpenArgs(ToolArgs):
    name: str = Field(
        min_length=1, max_length=60, description="An app or website from the PC's list"
    )
    device: str | None = DeviceName


class DeviceOnly(ToolArgs):
    device: str | None = DeviceName


class FilesListArgs(ToolArgs):
    path: str = Field(default="", max_length=300, description="A folder inside the Vero folder")
    device: str | None = DeviceName

    @field_validator("path")
    @classmethod
    def _path(cls, v: str) -> str:
        try:
            return check_path(v, allow_root=True)
        except ToolError as exc:
            raise ValueError(str(exc)) from None


class FilesReadArgs(ToolArgs):
    path: str = Field(min_length=1, max_length=300)
    device: str | None = DeviceName

    @field_validator("path")
    @classmethod
    def _path(cls, v: str) -> str:
        try:
            return check_path(v)
        except ToolError as exc:
            raise ValueError(str(exc)) from None


class FilesWriteArgs(FilesReadArgs):
    content: str = Field(max_length=200_000)


async def _run(ctx: ToolContext, job: str, device: str | None, args: dict[str, Any]) -> str:
    try:
        with ctx.db.session() as db:
            d = svc.pick(db, ctx.user_id, job, device)
            if job == "open":
                wanted = str(args["name"]).strip().lower()
                item = next((i for i in d.launch_list if i["name"].lower() == wanted), None)
                if item is None:
                    names = ", ".join(i["name"] for i in d.launch_list) or "nothing yet"
                    raise ToolError(
                        f"'{args['name']}' isn't on {d.name}'s list. Its list: {names}."
                    )
                args = {"name": item["name"], "target": item["target"]}
            a = svc.queue(db, d, job, args)
            name, action_id = d.name, a.id
            db.commit()
        done = await svc.wait_for(ctx.db, action_id)
    except svc.DeviceError as exc:
        raise ToolError(str(exc)) from None
    if done.status == "expired":
        raise ToolError(
            f"{name} didn't answer. It may be off, asleep, or the helper is paused there."
        )
    if done.status == "failed":
        raise ToolError(f"{name}: {done.result or 'the job failed'}")
    return f"{name}: {done.result or 'done'}"


async def _notify(ctx: ToolContext, a: NotifyArgs) -> str:
    return await _run(ctx, "notify", a.device, {"title": a.title, "message": a.message})


async def _media(ctx: ToolContext, a: MediaArgs) -> str:
    return await _run(ctx, "media", a.device, {"action": a.action})


async def _open(ctx: ToolContext, a: OpenArgs) -> str:
    return await _run(ctx, "open", a.device, {"name": a.name})


async def _lock(ctx: ToolContext, a: DeviceOnly) -> str:
    return await _run(ctx, "lock", a.device, {})


async def _screenshot(ctx: ToolContext, a: DeviceOnly) -> str:
    return await _run(ctx, "screenshot", a.device, {})


async def _files_list(ctx: ToolContext, a: FilesListArgs) -> str:
    return await _run(ctx, "files", a.device, {"op": "list", "path": a.path})


async def _files_read(ctx: ToolContext, a: FilesReadArgs) -> str:
    return await _run(ctx, "files", a.device, {"op": "read", "path": a.path})


async def _files_write(ctx: ToolContext, a: FilesWriteArgs) -> str:
    return await _run(ctx, "files", a.device, {"op": "write", "path": a.path, "content": a.content})


PC_NOTIFY = ToolSpec(
    "pc_notify",
    "Show a short pop-up message on one of the person's PCs (Vero Helper).",
    NotifyArgs,
    "write",
    _notify,
    untrusted_output=False,
)
PC_MEDIA = ToolSpec(
    "pc_media",
    "Play/pause, next, previous, volume up/down or mute on one of the person's PCs.",
    MediaArgs,
    "write",
    _media,
    untrusted_output=False,
)
PC_OPEN = ToolSpec(
    "pc_open",
    "Open an app or website on one of the person's PCs. Only names on that PC's list "
    "(Settings → Devices) work.",
    OpenArgs,
    "exec",
    _open,
    untrusted_output=False,
    always_ask=True,
)
PC_LOCK = ToolSpec(
    "pc_lock",
    "Lock the screen of one of the person's PCs.",
    DeviceOnly,
    "exec",
    _lock,
    untrusted_output=False,
    always_ask=True,
)
PC_SCREENSHOT = ToolSpec(
    "pc_screenshot",
    "Take a screenshot on one of the person's PCs. It is saved in the Vero folder on that "
    "PC (Screenshots), never sent to Vero; the result is its file name.",
    DeviceOnly,
    "exec",
    _screenshot,
    untrusted_output=False,
    always_ask=True,
)
PC_FILES_LIST = ToolSpec(
    "pc_files_list",
    "List files in the Vero folder on one of the person's PCs.",
    FilesListArgs,
    "exec",
    _files_list,
    always_ask=True,
)
PC_FILES_READ = ToolSpec(
    "pc_files_read",
    "Read a text file from the Vero folder on one of the person's PCs.",
    FilesReadArgs,
    "exec",
    _files_read,
    external_content=True,
    always_ask=True,
)
PC_FILES_WRITE = ToolSpec(
    "pc_files_write",
    "Save a text file in the Vero folder on one of the person's PCs (replaces a file of "
    "the same name).",
    FilesWriteArgs,
    "exec",
    _files_write,
    untrusted_output=False,
    always_ask=True,
)

BY_JOB: dict[str, tuple[ToolSpec, ...]] = {
    "notify": (PC_NOTIFY,),
    "media": (PC_MEDIA,),
    "open": (PC_OPEN,),
    "lock": (PC_LOCK,),
    "screenshot": (PC_SCREENSHOT,),
    "files": (PC_FILES_LIST, PC_FILES_READ, PC_FILES_WRITE),
}
NAMES = frozenset(t.name for group in BY_JOB.values() for t in group)


def device_tools(db: Any, user_id: str) -> dict[str, ToolSpec]:
    """The helper tools this person's PCs allow right now, and reading a phone's messages."""
    from vero.agent.tools.phone import PHONE_MESSAGES
    from vero.models import Device
    from vero.services.phone import has_phone

    with db.session() as s:
        phone = has_phone(s, user_id)
        jobs = {
            j
            for d in s.query(Device).filter(Device.user_id == user_id, Device.paused.is_(False))
            for j in d.jobs
        }
    tools = {t.name: t for job in jobs for t in BY_JOB.get(job, ())}
    return {**tools, PHONE_MESSAGES.name: PHONE_MESSAGES} if phone else tools
