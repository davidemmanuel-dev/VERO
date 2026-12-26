"""Memory tools. The model can suggest a memory (the user reviews it), search saved
memories, and ask to forget one (always needs the user's click)."""

from __future__ import annotations

from pydantic import Field
from sqlalchemy import select

from vero.agent.tools.base import ToolArgs, ToolContext, ToolError, ToolSpec
from vero.models import Memory
from vero.services.memory import (
    MAX_CONTENT,
    MemoryRejected,
    delete_memory,
    find_duplicate,
    get_memory,
    propose_memory,
    similar_memories,
)

MAX_PROPOSALS_PER_TURN = 3


class MemoryPropose(ToolArgs):
    content: str = Field(
        min_length=1,
        max_length=MAX_CONTENT,
        description="One short, self-contained fact or preference about the user",
    )
    replaces: str | None = Field(
        default=None,
        pattern=r"^[a-f0-9]{32}$",
        description=(
            "Id of a saved memory this one corrects or updates (it moved, changed, is no "
            "longer true). Approving the suggestion then replaces that memory."
        ),
    )


class MemorySearch(ToolArgs):
    query: str = Field(min_length=1, max_length=200)


class MemoryForget(ToolArgs):
    id: str = Field(pattern=r"^[a-f0-9]{32}$", description="The id shown next to the memory")


async def _propose(ctx: ToolContext, a: MemoryPropose) -> str:
    made: list[str] = ctx.extra.setdefault("memory_proposals", [])
    if len(made) >= MAX_PROPOSALS_PER_TURN:
        raise ToolError("Enough memory suggestions for one reply; let the user review them.")
    warned: set[str] = ctx.extra.setdefault("memory_similar_warned", set())
    with ctx.db.session() as db:
        # An exact repeat is answered below ("already saved"), not as a similar memory.
        if (
            a.replaces is None
            and a.content not in warned
            and find_duplicate(db, ctx.user_id, a.content) is None
        ):
            # Before adding a second note about the same thing, let the model decide whether
            # this updates the old one, adds to it, or is already covered.
            alike = [
                m for m in similar_memories(db, ctx.user_id, a.content) if m.content != a.content
            ]
            if alike:
                warned.add(a.content)
                lines = "\n".join(f"- [{m.id}] {m.content}" for m in alike)
                return (
                    "Not suggested yet: the user already has a similar memory.\n"
                    f"{lines}\n"
                    "If the new one corrects or updates it, call memory_propose again with "
                    "replaces set to that id. If it is already covered, don't suggest it. If it "
                    "is really a separate fact, call memory_propose again with the same content."
                )
        try:
            p = propose_memory(
                db,
                ctx.settings,
                ctx.user_id,
                a.content,
                conversation_id=ctx.conversation_id,
                flagged=bool(ctx.extra.get("tainted")),
                replaces=a.replaces,
            )
        except MemoryRejected as exc:
            raise ToolError(str(exc)) from None
        if not p.created:
            state = "already saved" if p.memory.status == "active" else "already waiting for review"
            return f"Nothing new: this is {state}."
        made.append(p.memory.id)
        if a.replaces:
            return (
                "Suggested as an update. If the user saves it, it replaces the old memory; "
                "nothing has changed yet. Tell them briefly what you suggested updating."
            )
        return (
            "Suggested. The user will see it and decide whether to save it; it is not "
            "saved yet. Tell them briefly what you suggested remembering."
        )


async def _search(ctx: ToolContext, a: MemorySearch) -> str:
    words = [w for w in a.query.casefold().split() if len(w) > 1][:8]
    with ctx.db.session() as db:
        items = list(
            db.scalars(
                select(Memory)
                .where(
                    Memory.user_id == ctx.user_id,
                    Memory.status == "active",
                    # Tools run only for cloud-capable chats: sensitive ones stay out.
                    Memory.sensitive.is_(False),
                )
                .order_by(Memory.updated_at.desc())
            )
        )
    hits = [m for m in items if any(w in m.content.casefold() for w in words)][:20]
    if not hits:
        return "No saved memories match."
    return "\n".join(f"- [{m.id}] {m.content}" for m in hits)


async def _forget(ctx: ToolContext, a: MemoryForget) -> str:
    with ctx.db.session() as db:
        m = get_memory(db, ctx.user_id, a.id)
        if m is None or m.sensitive:  # never shown to this model, so never its to delete
            raise ToolError("No memory with that id")
        delete_memory(db, m, action="memory.forgotten")
        db.commit()
    return "Forgotten."


MEMORY_PROPOSE = ToolSpec(
    "memory_propose",
    "Suggest something to remember about the user across chats. The user reviews it "
    "before it is saved.",
    MemoryPropose,
    # Only creates a suggestion; nothing reaches memory without the user's review.
    "safe",
    _propose,
    untrusted_output=False,
)
MEMORY_SEARCH = ToolSpec(
    "memory_search",
    "Search the memories the user has saved.",
    MemorySearch,
    "safe",
    _search,
    # Memories were each approved by the user.
    untrusted_output=False,
)
MEMORY_FORGET = ToolSpec(
    "memory_forget",
    "Delete a saved memory by id. Always asks the user first.",
    MemoryForget,
    "write",
    _forget,
    untrusted_output=False,
    always_ask=True,
)
MEMORY_TOOLS = [MEMORY_PROPOSE, MEMORY_SEARCH, MEMORY_FORGET]
