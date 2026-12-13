"""Knowledge graph tools: suggest a dated fact about a person, project, place,
organisation or goal (the user reviews it), and ask questions of the approved facts,
including "when" questions ("what did I decide about X last month") and "why" questions
(a fact can record its reason and the earlier fact that led to it: the causal view)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import numpy as np
from pydantic import Field

from vero.agent.tools.base import ToolArgs, ToolContext, ToolError, ToolSpec
from vero.knowledge.embeddings import normalize
from vero.services import graph
from vero.services.memory import MemoryRejected

MAX_PROPOSALS_PER_TURN = 3

Kind = Literal["person", "project", "place", "organisation", "goal", "other"]
Predicate = Literal["works_on", "decided", "prefers", "deadline", "related_to"]


class GraphPropose(ToolArgs):
    subject: str = Field(
        min_length=1, max_length=graph.MAX_NAME, description='Who or what, e.g. "Ada" or "me"'
    )
    subject_kind: Kind
    predicate: Predicate = Field(
        description="works_on (person→project), decided (a decision, in value), prefers, "
        "deadline (date in `when`), related_to"
    )
    object: str | None = Field(
        default=None, max_length=graph.MAX_NAME, description="Another entry it links to"
    )
    object_kind: Kind | None = None
    value: str | None = Field(
        default=None, max_length=graph.MAX_VALUE, description="A short value, e.g. the decision"
    )
    when: str | None = Field(
        default=None, max_length=40, description="When it happened or is due: YYYY-MM-DD"
    )
    description: str | None = Field(
        default=None, max_length=graph.MAX_DESCRIPTION, description="Who/what the subject is"
    )
    reason: str | None = Field(
        default=None,
        max_length=graph.MAX_VALUE,
        description="Why, in the user's words, if they said (e.g. the decision's reason)",
    )
    because: str | None = Field(
        default=None,
        max_length=40,
        description="The earlier saved fact that led to this one, by its id from a graph query, "
        'e.g. "f:1a2b3c4d"',
    )


class GraphQuery(ToolArgs):
    about: str | None = Field(default=None, max_length=200, description="An entry's name or words")
    predicate: Predicate | None = None
    since: str | None = Field(default=None, max_length=40, description="YYYY-MM-DD")
    until: str | None = Field(default=None, max_length=40, description="YYYY-MM-DD")
    last_days: int | None = Field(
        default=None, ge=1, le=3650, description='Only the last N days, e.g. 31 for "last month"'
    )
    intent: Literal["what", "when", "why", "who"] = Field(
        default="what",
        description="what: newest first. when: a timeline, oldest first. why: each fact with "
        "the earlier facts that led to it, causes first. who: grouped by person or thing.",
    )


async def _propose(ctx: ToolContext, a: GraphPropose) -> str:
    made: list[str] = ctx.extra.setdefault("graph_proposals", [])
    if len(made) >= MAX_PROPOSALS_PER_TURN:
        raise ToolError("Enough graph suggestions for one reply; let the user review them.")
    with ctx.db.session() as db:
        try:
            p = graph.propose(
                db,
                ctx.settings,
                ctx.user_id,
                subject=a.subject,
                subject_kind=a.subject_kind,
                predicate=a.predicate,
                object_name=a.object,
                object_kind=a.object_kind,
                value=a.value,
                when=a.when,
                description=a.description,
                reason=a.reason,
                because=a.because,
                conversation_id=ctx.conversation_id,
                flagged=bool(ctx.extra.get("tainted")),
                auto_save=bool(ctx.extra.get("graph_auto_save")),
            )
        except MemoryRejected as exc:
            raise ToolError(str(exc)) from None
        if not p.created:
            return "Nothing new: this fact is already known or waiting for review."
        made.append(p.relation.id)
        if p.relation.status == "active":
            return "Saved to the knowledge graph (the user allows saving without review)."
        return (
            "Suggested. The user will review it in the knowledge graph before it is saved. "
            "Tell them briefly what you suggested."
        )


async def _query(ctx: ToolContext, a: GraphQuery) -> str:
    now = datetime.now(UTC)
    try:
        since = graph.parse_when(a.since)
        until = graph.parse_when(a.until)
    except MemoryRejected as exc:
        raise ToolError(str(exc)) from None
    if until is not None and a.until and len(a.until.strip()) == 10:
        until += timedelta(days=1)  # a date means the whole day
    if a.last_days:
        since = max(since or datetime.min.replace(tzinfo=UTC), now - timedelta(days=a.last_days))
    knowledge = ctx.extra.get("knowledge")
    embedder = getattr(knowledge, "embedder", None)
    vector = None
    with ctx.db.session() as db:
        if embedder is not None and a.about:
            await graph.embed_missing(db, ctx.user_id, embedder)
            try:
                v = (await embedder.embed([a.about]))[0]
                vector = normalize(np.asarray(v, dtype=np.float32))
            except Exception:
                vector = None
        rels = graph.query(
            db,
            ctx.user_id,
            about=a.about,
            predicate=a.predicate,
            since=since,
            until=until,
            query_vector=vector,
            model=getattr(embedder, "model", None),
        )
        order = "newest first"
        if a.intent == "when":
            rels.reverse()
            order = "a timeline, oldest first"
            lines = graph.describe(db, ctx.user_id, rels)
        elif a.intent == "why":
            order = "each with what led to it, causes first"
            lines = graph.explain(db, ctx.user_id, rels[:10])
        elif a.intent == "who":
            order = "grouped by who or what they are about"
            lines = _grouped(db, ctx.user_id, rels)
        else:
            lines = graph.describe(db, ctx.user_id, rels)
    head = f"Today is {now.date().isoformat()}."
    if not lines:
        return f"{head} No saved facts match."
    return f"{head} Saved facts, {order}:\n" + "\n".join(lines)


def _grouped(db: Any, user_id: str, rels: list[Any]) -> list[str]:
    by: dict[str, list[Any]] = {}
    for r in rels:
        by.setdefault(r.subject_id, []).append(r)
    out: list[str] = []
    for subject_id, group in by.items():
        name = graph.get_entity(db, user_id, subject_id).name
        out.append(f"{name}:")
        out += ["  " + x for x in graph.describe(db, user_id, group)]
    return out


GRAPH_PROPOSE = ToolSpec(
    "memory_graph_propose",
    "Suggest a fact for the user's knowledge graph: people, projects, places, organisations "
    "and goals, and how they relate (works_on, decided, prefers, deadline, related_to), with "
    'a date when there is one. When the user says why ("because ..."), put it in reason; '
    "if an earlier saved fact led to this one, give its id in because. The user reviews it "
    "before it is saved.",
    GraphPropose,
    # Only creates a suggestion; nothing is used until the user approves it.
    "safe",
    _propose,
    untrusted_output=False,
)
GRAPH_QUERY = ToolSpec(
    "memory_graph_query",
    "Look up saved facts about the user's people, projects, places, organisations and goals: "
    "who works on what, decisions, preferences, deadlines. Filter by name, relation and time "
    '(since/until dates, or last_days for "last week" / "last month"). Set intent: "why" '
    'for why/what-caused questions (causes are shown before effects), "when" for a '
    'timeline, "who" to group by person or thing. Each fact has an id like [f:1a2b3c4d].',
    GraphQuery,
    "safe",
    _query,
    # Every fact was approved by the user.
    untrusted_output=False,
)
GRAPH_TOOLS = [GRAPH_PROPOSE, GRAPH_QUERY]
