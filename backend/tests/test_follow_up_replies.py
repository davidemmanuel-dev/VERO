"""Follow-ups notice replies: Gmail is asked only whether a message from the person
arrived since; no message is opened, nothing is sent, and the follow-up is closed only
when the user accepts the suggestion."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests import test_google
from tests.test_google import FakeGoogle, connect
from vero.api import chief

settings, fake = test_google.settings, test_google.fake


def test_a_reply_is_noticed_but_never_read(
    app: FastAPI, owner: TestClient, fake: FakeGoogle
) -> None:
    chief._last_check.clear()
    bad = owner.post("/api/follow-ups", json={"who": "X", "what": "y", "email": "a b@c.com"})
    assert bad.status_code == 422
    ada = owner.post(
        "/api/follow-ups",
        json={"who": "Ada", "what": "the contract", "email": "Ada@Example.com"},
    ).json()
    assert ada["email"] == "ada@example.com" and ada["replied_at"] is None
    owner.post("/api/follow-ups", json={"who": "Bob", "what": "the invoice", "email": "bob@x.io"})
    owner.post("/api/follow-ups", json={"who": "Cy", "what": "no address"})

    # Not connected: nothing to check, said plainly.
    r = owner.post("/api/follow-ups/check")
    assert r.json() == {"replied": 0, "connected": False}

    chief._last_check.clear()
    connect(owner, fake, ["email"])
    fake.senders = {"ada@example.com"}
    r = owner.post("/api/follow-ups/check")
    assert r.json() == {"replied": 1, "connected": True}
    # Asked only "any message from them since?": one list per address, nothing opened.
    lists = [q for q in fake.requests if q.url.path.endswith("/messages")]
    assert sorted(q.url.params["q"].split()[0] for q in lists) == [
        "from:ada@example.com",
        "from:bob@x.io",
    ]
    assert all(q.method == "GET" and q.url.params["maxResults"] == "1" for q in lists)
    assert not [q for q in fake.requests if "/messages/" in q.url.path]
    assert owner.post("/api/follow-ups/check").status_code == 429  # not again at once

    items = {f["who"]: f for f in owner.get("/api/follow-ups").json()}
    assert items["Ada"]["replied_at"] and not items["Ada"]["done"]  # not closed for you
    assert items["Bob"]["replied_at"] is None

    from datetime import UTC, datetime

    from vero.models import User
    from vero.services import reviews

    with app.state.db.session() as db:
        uid = db.query(User).filter_by(username="owner").one().id
        facts = reviews.gather_morning(db, uid, datetime.now(UTC), "UTC")
    assert "- Ada: the contract (0 days) (they have emailed you since)" in facts

    sugs = owner.get("/api/suggestions").json()
    rep = next(s for s in sugs if s["kind"] == "replied")
    assert "Ada" in rep["title"] and "didn't read" in rep["body"]
    assert not any(s["kind"] == "waiting" and "Ada" in s["title"] for s in sugs)
    assert owner.post(f"/api/suggestions/{rep['id']}/accept").status_code == 200
    items = {f["who"]: f for f in owner.get("/api/follow-ups").json()}
    assert items["Ada"]["done"]
    assert fake.sent == [] and fake.drafts == []

    # A new address means looking again.
    bob = items["Bob"]["id"]
    r = owner.patch(f"/api/follow-ups/{bob}", json={"email": ""})
    assert r.json()["email"] is None


def test_replies_are_checked_per_person(app: FastAPI, owner: TestClient, fake: FakeGoogle) -> None:
    from tests.conftest import login, make_user

    chief._last_check.clear()
    connect(owner, fake, ["email"])
    make_user(app, "bea", "correct horse battery staple bea")
    bea = login(app, "bea", "correct horse battery staple bea")
    fid = bea.post(
        "/api/follow-ups", json={"who": "Ada", "what": "x", "email": "ada@example.com"}
    ).json()["id"]
    owner.post("/api/follow-ups/check")
    assert not [q for q in fake.requests if q.url.path.endswith("/messages")]  # not bea's
    assert owner.patch(f"/api/follow-ups/{fid}", json={"done": True}).status_code == 404


def test_a_reply_restarts_the_nudge_clock(app: FastAPI, owner: TestClient) -> None:
    from datetime import UTC, datetime, timedelta

    from vero.models import FollowUp, User
    from vero.services import suggestions as sug

    now = datetime.now(UTC)
    with app.state.db.session() as db:
        uid = db.query(User).filter_by(username="owner").one().id
        old = now - timedelta(days=20)
        db.add(FollowUp(user_id=uid, who="Ada", what="a", created_at=old,
                        replied_at=now - timedelta(days=1)))  # fmt: skip
        db.add(FollowUp(user_id=uid, who="Bob", what="b", created_at=old,
                        replied_at=now - timedelta(days=5)))  # fmt: skip
        db.commit()
        sug.refresh(db, uid, now)
        db.commit()
        titles = [s.title for s in sug.list_new(db, uid, include_sensitive=False)]
    assert not any(t.startswith("Still waiting on Ada") for t in titles)  # heard 1 day ago
    assert any(t.startswith("Still waiting on Bob") and "5 days" in t for t in titles)
    assert sum("emailed you since" in t for t in titles) == 2
