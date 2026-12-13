"""Sensitive memories and knowledge bases: never given to a cloud model.

Private chats (a local model only) are where they are used; see test_private.py for the
zero-network check of that path.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.conftest import login, make_user, parse_sse
from tests.test_knowledge import ConceptEmbedder, new_kb, upload, wait
from vero.agent.tools.base import ToolContext, ToolError
from vero.agent.tools.memory import MemoryForget, _forget
from vero.config import Settings
from vero.models import AuditLog, Chunk, Document, User


def _send(c: TestClient, cid: str, text: str, model: str = "fake:tools") -> list[Any]:
    r = c.post(f"/api/chats/{cid}/messages", json={"content": text, "model": model})
    assert r.status_code == 200, r.text
    return parse_sse(r.text)


def _tool_output(events: list[Any]) -> str:
    return str(next(d for k, d in events if k == "tool_end")["output"])


def test_sensitive_memories_never_reach_a_cloud_model(
    owner: TestClient, app: FastAPI, settings: Settings
) -> None:
    fake = app.state.registry.resolve("fake:echo")[0]
    owner.post("/api/memory", json={"content": "Prefers tea to coffee"})
    r = owner.post("/api/memory", json={"content": "Blood type is O negative", "sensitive": True})
    assert r.status_code == 201 and r.json()["sensitive"] is True
    mid = r.json()["id"]
    cid = owner.post("/api/chats", json={"model": "fake:tools"}).json()["id"]

    _send(owner, cid, "hello", model="fake:echo")
    extra = fake.requests[-1].system_extra
    assert "Prefers tea to coffee" in extra and "O negative" not in extra

    # The model can't find it, or delete it, with its tools either.
    out = _tool_output(_send(owner, cid, 'tool: memory_search {"query": "blood type negative"}'))
    assert "O negative" not in out and "No saved memories match" in out
    # memory_forget always asks first; called directly, it refuses a sensitive id.
    with app.state.db.session() as db:
        uid = db.scalar(select(User.id).where(User.username == "owner"))
    assert uid
    ctx = ToolContext(user_id=uid, conversation_id=cid, db=app.state.db, settings=settings)
    with pytest.raises(ToolError, match="No memory with that id"):
        owner.portal.call(_forget, ctx, MemoryForget(id=mid))  # type: ignore[attr-defined]
    assert any(m["id"] == mid for m in owner.get("/api/memory").json()["items"])

    # Unmark it: from the next turn on, a cloud model may see it again.
    r = owner.patch(f"/api/memory/{mid}", json={"sensitive": False})
    assert r.status_code == 200 and r.json()["sensitive"] is False
    assert r.json()["content"] == "Blood type is O negative"  # unchanged
    _send(owner, cid, "hello again", model="fake:echo")
    assert "O negative" in fake.requests[-1].system_extra
    # Mark it again, and editing keeps the label.
    owner.patch(f"/api/memory/{mid}", json={"sensitive": True})
    r = owner.patch(f"/api/memory/{mid}", json={"content": "Blood type: O negative"})
    assert r.json()["sensitive"] is True
    _send(owner, cid, "once more", model="fake:echo")
    assert "O negative" not in fake.requests[-1].system_extra

    with app.state.db.session() as db:
        actions = list(db.scalars(select(AuditLog.action).where(AuditLog.action.like("memory.%"))))
    assert "memory.sensitive" in actions and "memory.not_sensitive" in actions


def test_marking_an_existing_memory_sensitive_when_adding_it_again(owner: TestClient) -> None:
    mid = owner.post("/api/memory", json={"content": "Salary is 50k"}).json()["id"]
    r = owner.post("/api/memory", json={"content": "salary is 50K", "sensitive": True})
    assert r.json()["id"] == mid and r.json()["sensitive"] is True


def test_sensitive_knowledge_bases_are_not_searched_by_the_model(owner: TestClient) -> None:
    normal = new_kb(owner, "Work")
    private = new_kb(owner, "Medical")
    upload(owner, normal, "work.txt", b"The quarterly report is due on Friday.")
    upload(owner, private, "lab.txt", b"The quarterly lab report shows high cholesterol.")
    wait(owner)
    r = owner.patch(f"/api/knowledge/{private}", json={"sensitive": True})
    assert r.status_code == 200 and r.json()["sensitive"] is True
    assert {k["name"]: k["sensitive"] for k in owner.get("/api/knowledge").json()} == {
        "Work": False,
        "Medical": True,
    }

    cid = owner.post("/api/chats", json={"model": "fake:tools"}).json()["id"]
    events = _send(owner, cid, 'tool: knowledge_search {"query": "quarterly report"}')
    out = _tool_output(events)
    assert "work.txt" in out and "lab.txt" not in out and "cholesterol" not in out
    done = next(d for k, d in events if k == "done")
    assert [s["document_name"] for s in done["sources"]] == ["work.txt"]

    # Its documents are still the owner's to open.
    docs = owner.get(f"/api/knowledge/{private}/documents").json()
    assert [d["name"] for d in docs] == ["lab.txt"]


def test_sensitive_documents_are_never_sent_to_the_embedding_service(
    owner: TestClient, app: FastAPI
) -> None:
    calls: list[str] = []

    class Recorder(ConceptEmbedder):
        async def embed(self, texts: list[str]) -> Any:
            calls.extend(texts)
            return await super().embed(texts)

    app.state.knowledge.embedder = Recorder()
    kid = new_kb(owner, "Health")
    upload(owner, kid, "before.txt", b"Notes about my car and an apple.")
    wait(owner)
    assert calls  # a normal knowledge base is embedded

    # Marking it sensitive drops the vectors it already has.
    owner.patch(f"/api/knowledge/{kid}", json={"sensitive": True})
    with app.state.db.session() as db:
        doc = db.scalar(select(Document).where(Document.knowledge_base_id == kid))
        assert doc is not None and doc.embedding_model is None
        assert all(
            c.embedding is None
            for c in db.scalars(select(Chunk).where(Chunk.document_id == doc.id))
        )
        audit = db.scalar(select(AuditLog).where(AuditLog.action == "knowledge.sensitive"))
        assert audit is not None and audit.detail["vectors_dropped"] == 1

    # New files in it are never embedded.
    calls.clear()
    upload(owner, kid, "after.txt", b"A banana and a vehicle.")
    wait(owner)
    assert calls == []

    # A knowledge base can be sensitive from the start.
    r = owner.post("/api/knowledge", json={"name": "Finance", "sensitive": True})
    assert r.status_code == 201 and r.json()["sensitive"] is True
    upload(owner, r.json()["id"], "bank.txt", b"An apple a day.")
    wait(owner)
    assert calls == []


def test_only_the_owner_can_change_the_label(owner: TestClient, app: FastAPI) -> None:
    mid = owner.post("/api/memory", json={"content": "Likes jazz"}).json()["id"]
    kid = new_kb(owner, "Mine")
    make_user(app, "other")
    other = login(app, "other")
    assert other.patch(f"/api/memory/{mid}", json={"sensitive": True}).status_code == 404
    assert other.patch(f"/api/knowledge/{kid}", json={"sensitive": True}).status_code == 404


def test_export_keeps_the_label(owner: TestClient) -> None:
    owner.post("/api/memory", json={"content": "Allergic to peanuts", "sensitive": True})
    owner.post("/api/knowledge", json={"name": "Health", "sensitive": True})
    r = owner.post("/api/account/export")
    assert r.status_code == 200, r.text
    data = r.json()
    assert any(m["sensitive"] for m in data["memories"])
    assert any(k["sensitive"] for k in data["knowledge_bases"])
