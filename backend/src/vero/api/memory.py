"""Long-term memory: review the model's suggestions, and add, edit or delete memories.

Only the signed-in user (session + CSRF) can make a memory active; the model can only
create pending suggestions through the memory_propose tool.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from vero.api.deps import current_user, get_db
from vero.api.schemas import (
    MemoryApproveIn,
    MemoryIn,
    MemoryListOut,
    MemoryOut,
    MemoryPatch,
    MemorySettingsIn,
    ObjId,
)
from vero.config import Settings
from vero.models import Memory, User
from vero.services.memory import (
    MemoryLimit,
    MemoryRejected,
    add_memory,
    approve_memory,
    clear_memories,
    delete_memory,
    edit_memory,
    get_memory,
    list_memories,
    set_memory_sensitive,
)
from vero.services.prefs import PrefError

router = APIRouter(prefix="/api/memory", tags=["memory"])


def _settings(request: Request) -> Settings:
    s: Settings = request.app.state.settings
    return s


def _out(m: Memory) -> MemoryOut:
    return MemoryOut.model_validate(m, from_attributes=True)


def _with_replaced(items: list[Memory]) -> list[MemoryOut]:
    """Each suggestion that updates a memory shows the saved text it would replace."""
    saved = {m.id: m.content for m in items if m.status == "active"}
    out: list[MemoryOut] = []
    for m in items:
        o = _out(m)
        if m.status == "pending" and m.replaces_id:
            o.replaces_content = saved.get(m.replaces_id)
            if o.replaces_content is None:
                o.replaces_id = None  # the old memory is gone: it's a plain suggestion now
        out.append(o)
    return out


def _owned(db: Session, user: User, mid: str) -> Memory:
    m = get_memory(db, user.id, mid)
    if m is None:
        raise HTTPException(404, "Memory not found")
    return m


def _rejected(exc: MemoryRejected) -> HTTPException:
    return HTTPException(409 if isinstance(exc, MemoryLimit) else 400, str(exc))


@router.get("", response_model=MemoryListOut)
def memories(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> MemoryListOut:
    s = _settings(request)
    return MemoryListOut(
        available=s.enable_memory,
        enabled=request.app.state.prefs.value(db, user, "memory.enabled"),
        max_items=s.memory_max_items,
        items=_with_replaced(list_memories(db, user.id)),
    )


@router.put("/settings", status_code=204)
def set_enabled(
    body: MemorySettingsIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    """Kept for the memory panel; the same as PUT /api/settings/memory.enabled."""
    try:
        request.app.state.prefs.set_mine(db, user, "memory.enabled", body.enabled)
    except PrefError as exc:
        raise HTTPException(403 if "locked" in str(exc) else 400, str(exc)) from None
    db.commit()


@router.post("", response_model=MemoryOut, status_code=201)
def add(
    body: MemoryIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MemoryOut:
    try:
        m = add_memory(db, _settings(request), user.id, body.content, sensitive=body.sensitive)
    except MemoryRejected as exc:
        raise _rejected(exc) from None
    db.commit()
    return _out(m)


@router.patch("/{mid}", response_model=MemoryOut)
def edit(
    mid: ObjId, body: MemoryPatch, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> MemoryOut:
    m = _owned(db, user, mid)
    try:
        if body.content is not None:
            edit_memory(db, m, body.content)
    except MemoryRejected as exc:
        raise _rejected(exc) from None
    if body.sensitive is not None:
        set_memory_sensitive(db, m, body.sensitive)
    db.commit()
    return _out(m)


@router.post("/{mid}/approve", response_model=MemoryOut)
def approve(
    mid: ObjId,
    body: MemoryApproveIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> MemoryOut:
    m = _owned(db, user, mid)
    try:
        approve_memory(db, _settings(request), m, body.content)
    except MemoryRejected as exc:
        raise _rejected(exc) from None
    db.commit()
    return _out(m)


@router.post("/{mid}/reject", status_code=204)
def reject(mid: ObjId, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    m = _owned(db, user, mid)
    if m.status != "pending":
        raise HTTPException(409, "Only suggestions can be rejected; delete saved memories")
    delete_memory(db, m, action="memory.rejected")
    db.commit()


@router.delete("/{mid}", status_code=204)
def delete(mid: ObjId, user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    delete_memory(db, _owned(db, user, mid))
    db.commit()


@router.delete("", status_code=204)
def clear(user: User = Depends(current_user), db: Session = Depends(get_db)) -> None:
    clear_memories(db, user.id)
    db.commit()
