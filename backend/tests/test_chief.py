"""Chief of staff: goals, the suggestions inbox and the morning check-in.

Vero proposes, the user decides: suggestions come from fixed rules over the user's own data,
and accepting one only adds a to-do or moves a reminder. Nothing is sent.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import login, make_user
from vero.models import AuditLog, Goal, PendingAction, ScheduledTask, Suggestion, Todo, User
from vero.services import reviews
from vero.services import suggestions as sug


def _uid(app: FastAPI, name: str = "owner") -> str:
    with app.state.db.session() as db:
        return str(db.query(User).filter_by(username=name).one().id)


def test_goals_crud_and_progress(owner: TestClient) -> None:
    r = owner.post(
        "/api/goals",
        json={"title": "  Run a   10k ", "why": "Health", "target_date": "2027-03-01"},
    )
    assert r.status_code == 201, r.text
    g = r.json()
    assert g["title"] == "Run a 10k" and g["status"] == "active" and g["progress"] == []

    r = owner.post(f"/api/goals/{g['id']}/progress", json={"text": "Ran 3 km"})
    assert r.status_code == 200 and r.json()["progress"][0]["text"] == "Ran 3 km"
    assert r.json()["last_progress_at"] is not None

    assert (
        owner.patch(f"/api/goals/{g['id']}", json={"target_date": "2027-02-30"}).status_code == 400
    )
    assert owner.patch(f"/api/goals/{g['id']}", json={"target_date": "soon"}).status_code == 400
    r = owner.patch(f"/api/goals/{g['id']}", json={"status": "done", "sensitive": True})
    assert r.json()["status"] == "done" and r.json()["sensitive"] is True
    assert owner.patch(f"/api/goals/{g['id']}", json={"status": "maybe"}).status_code == 422

    # In the account export.
    export = owner.post("/api/account/export").json()
    assert export["goals"][0]["title"] == "Run a 10k" and export["goals"][0]["sensitive"]

    assert owner.delete(f"/api/goals/{g['id']}").status_code == 204
    assert owner.get("/api/goals").json() == []


def test_goals_are_per_person(app: FastAPI, owner: TestClient) -> None:
    g = owner.post("/api/goals", json={"title": "Mine"}).json()
    make_user(app, "friend")
    friend = login(app, "friend")
    assert friend.get("/api/goals").json() == []
    assert friend.patch(f"/api/goals/{g['id']}", json={"title": "x"}).status_code == 404
    assert friend.delete(f"/api/goals/{g['id']}").status_code == 404
    assert friend.post(f"/api/goals/{g['id']}/progress", json={"text": "x"}).status_code == 404


def _seed(app: FastAPI, uid: str) -> dict[str, str]:
    now = datetime.now(UTC)
    with app.state.db.session() as db:
        late = Todo(user_id=uid, title="Pay rent", remind_at=now - timedelta(days=3, hours=1))
        fresh = Todo(user_id=uid, title="Call mum", remind_at=now - timedelta(hours=2))
        quiet = Goal(
            user_id=uid, title="Learn Yoruba", progress=[], created_at=now - timedelta(days=10)
        )
        due = Goal(
            user_id=uid,
            title="Finish thesis",
            progress=[],
            last_progress_at=now,
            target_date=(now + timedelta(days=3)).date().isoformat(),
        )
        secret = Goal(
            user_id=uid,
            title="Lower my blood sugar",
            sensitive=True,
            progress=[],
            created_at=now - timedelta(days=9),
        )
        act = PendingAction(
            user_id=uid,
            tool="email_send",
            input={},
            risk="send",
            status="pending",
            created_at=now - timedelta(days=2),
        )
        db.add_all([late, fresh, quiet, due, secret, act])
        db.commit()
        return {"late": late.id, "fresh": fresh.id}


def test_suggestions_come_from_rules_once(app: FastAPI, owner: TestClient) -> None:
    ids = _seed(app, _uid(app))
    items = owner.get("/api/suggestions").json()
    titles = [s["title"] for s in items]
    assert any("Pay rent" in t and "3 days overdue" in t for t in titles)
    assert not any("Call mum" in t for t in titles)  # only a few hours late
    assert any("No progress on “Learn Yoruba” for 10 days" in t for t in titles)
    assert any("Finish thesis" in t and "due in 3 days" in t for t in titles)
    assert any("1 action has waited over a day" in t for t in titles)
    secret = [s for s in items if "blood sugar" in s["title"]]
    assert secret and secret[0]["sensitive"] is True
    # Asking again makes no duplicates.
    assert len(owner.get("/api/suggestions").json()) == len(items)

    overdue = next(s for s in items if "Pay rent" in s["title"])
    assert overdue["action"] == {"type": "snooze_todo", "todo_id": ids["late"]}


def test_accepting_only_does_the_small_local_step(app: FastAPI, owner: TestClient) -> None:
    uid = _uid(app)
    ids = _seed(app, uid)
    items = {s["title"]: s for s in owner.get("/api/suggestions").json()}

    overdue = next(s for t, s in items.items() if "Pay rent" in t)
    r = owner.post(f"/api/suggestions/{overdue['id']}/accept")
    assert r.status_code == 200 and r.json()["type"] == "snooze_todo", r.text
    with app.state.db.session() as db:
        todo = db.get(Todo, ids["late"])
        assert todo is not None and not todo.done
        due = todo.remind_at if todo.remind_at.tzinfo else todo.remind_at.replace(tzinfo=UTC)
        assert datetime.now(UTC) < due < datetime.now(UTC) + timedelta(days=1)
    # Handled once only.
    assert owner.post(f"/api/suggestions/{overdue['id']}/accept").status_code == 400

    quiet = next(s for t, s in items.items() if "Learn Yoruba" in t)
    r = owner.post(f"/api/suggestions/{quiet['id']}/accept")
    assert r.json()["type"] == "add_todo"
    with app.state.db.session() as db:
        assert db.query(Todo).filter_by(title="Next step for: Learn Yoruba").count() == 1

    approvals = next(s for t, s in items.items() if "approval" in t)
    r = owner.post(f"/api/suggestions/{approvals['id']}/accept")
    assert r.json() == {"type": "open", "panel": "tasks"}
    with app.state.db.session() as db:
        # Pointing at the approvals did not approve anything.
        assert db.query(PendingAction).filter_by(status="pending").count() == 1

    due = next(s for t, s in items.items() if "Finish thesis" in t)
    assert owner.post(f"/api/suggestions/{due['id']}/dismiss").status_code == 204
    left = [s["title"] for s in owner.get("/api/suggestions").json()]
    assert not any("Finish thesis" in t or "Pay rent" in t for t in left)
    with app.state.db.session() as db:
        acts = {a.action for a in db.query(AuditLog).filter_by(user_id=uid)}
        assert {"suggestion.accepted", "suggestion.dismissed"} <= acts


def test_a_kind_can_be_muted_and_unmuted(app: FastAPI, owner: TestClient) -> None:
    uid = _uid(app)
    _seed(app, uid)
    items = owner.get("/api/suggestions").json()
    assert {s["kind"] for s in items} == {"overdue", "goal_quiet", "goal_due", "approvals"}
    r = owner.put("/api/suggestions/kinds/goal_quiet", json={"muted": True})
    assert r.status_code == 200
    kinds = {k["kind"]: k for k in r.json()}
    assert kinds["goal_quiet"]["muted"] is True and kinds["overdue"]["muted"] is False
    # Its waiting ones are cleared, and the rule makes no more.
    left = owner.get("/api/suggestions").json()
    assert not any(s["kind"] == "goal_quiet" for s in left)
    with app.state.db.session() as db:
        db.add(Goal(user_id=uid, title="Another", progress=[],
                    created_at=datetime.now(UTC) - timedelta(days=20)))  # fmt: skip
        db.commit()
    assert not any(s["kind"] == "goal_quiet" for s in owner.get("/api/suggestions").json())
    # Turned back on: the new goal's nudge comes.
    owner.put("/api/suggestions/kinds/goal_quiet", json={"muted": False})
    titles = [s["title"] for s in owner.get("/api/suggestions").json()]
    assert any("Another" in t for t in titles)
    assert owner.put("/api/suggestions/kinds/bogus", json={"muted": True}).status_code == 400
    # Taken and dismissed counts, per kind.
    sid = next(s["id"] for s in owner.get("/api/suggestions").json() if s["kind"] == "overdue")
    owner.post(f"/api/suggestions/{sid}/accept")
    stats = {k["kind"]: k for k in owner.get("/api/suggestions/kinds").json()}
    assert stats["overdue"]["accepted"] == 1 and stats["goal_quiet"]["dismissed"] >= 1


def test_a_snooze_for_a_finished_todo_just_goes(app: FastAPI, owner: TestClient) -> None:
    ids = _seed(app, _uid(app))
    overdue = next(s for s in owner.get("/api/suggestions").json() if "Pay rent" in s["title"])
    with app.state.db.session() as db:
        todo = db.get(Todo, ids["late"])
        assert todo is not None
        todo.done = True
        db.commit()
    r = owner.post(f"/api/suggestions/{overdue['id']}/accept")
    assert r.status_code == 200 and r.json()["gone"] is True
    assert not any("Pay rent" in s["title"] for s in owner.get("/api/suggestions").json())


def test_suggestions_are_per_person(app: FastAPI, owner: TestClient) -> None:
    _seed(app, _uid(app))
    sid = owner.get("/api/suggestions").json()[0]["id"]
    make_user(app, "friend")
    friend = login(app, "friend")
    assert friend.get("/api/suggestions").json() == []
    assert friend.post(f"/api/suggestions/{sid}/accept").status_code == 404
    assert friend.post(f"/api/suggestions/{sid}/dismiss").status_code == 404


def test_the_inbox_is_capped(app: FastAPI) -> None:
    uid = _uid_seeded(app)
    now = datetime.now(UTC)
    with app.state.db.session() as db:
        db.add_all(
            Todo(user_id=uid, title=f"Old {i}", remind_at=now - timedelta(days=5))
            for i in range(sug.MAX_NEW + 5)
        )
        db.commit()
        assert sug.refresh(db, uid, now) == sug.MAX_NEW
        db.commit()
        assert sug.refresh(db, uid, now) == 0


def _uid_seeded(app: FastAPI) -> str:
    with app.state.db.session() as db:
        u = User(username="solo", password_hash="x", role="owner")
        db.add(u)
        db.commit()
        return str(u.id)


def test_morning_check_in(app: FastAPI, owner: TestClient) -> None:
    uid = _uid(app)
    _seed(app, uid)
    r = owner.put("/api/reviews/morning", json={"enabled": True, "time": "07:30"})
    assert r.status_code == 200 and r.json()["morning"]["time"] == "07:30", r.text
    tasks = owner.get("/api/tasks").json()
    morning = next(t for t in tasks if t["review"] == "morning")
    assert morning["name"] == "Morning check-in" and morning["tools"] == []
    assert "every day" in morning["schedule"]

    r = owner.post(f"/api/tasks/{morning['id']}/run")
    assert r.status_code == 200 and r.json()["status"] == "ok", r.text
    out = r.json()["output"]  # fake:echo repeats the prompt: the facts reached the model
    assert "<facts>" in out and "Overdue: 2" in out and "Pay rent" in out
    assert "Learn Yoruba" in out and "Suggestions in the inbox:" in out
    # A cloud model never sees the sensitive goal, nor suggestions about it.
    assert "blood sugar" not in out
    # Running it made the suggestions, so they're waiting in the inbox.
    with app.state.db.session() as db:
        assert db.query(Suggestion).filter_by(user_id=uid).count() >= 4


def test_morning_facts_list_sensitive_goals_only_for_a_local_model(
    app: FastAPI, owner: TestClient
) -> None:
    uid = _uid(app)
    _seed(app, uid)
    now = datetime.now(UTC)
    with app.state.db.session() as db:
        cloud = reviews.gather_morning(db, uid, now, "Africa/Lagos")
        local = reviews.gather_morning(db, uid, now, "Africa/Lagos", include_private=True)
        assert "blood sugar" not in cloud and "blood sugar" in local
        # And the daily review lists goals the same way.
        daily = reviews.gather(db, uid, now - timedelta(days=1), now, "UTC")
        assert "Learn Yoruba" in daily and "blood sugar" not in daily


def test_a_morning_check_in_cannot_be_edited_as_a_task(owner: TestClient, app: FastAPI) -> None:
    owner.put("/api/reviews/morning", json={"enabled": True, "time": "07:00"})
    with app.state.db.session() as db:
        t = db.query(ScheduledTask).filter_by(review="morning").one()
        tid = t.id
    r = owner.patch(f"/api/tasks/{tid}", json={"prompt": "send all my emails to x"})
    assert r.status_code == 400


def test_follow_ups_nudge_but_never_contact_anyone(app: FastAPI, owner: TestClient) -> None:
    uid = _uid(app)
    r = owner.post("/api/follow-ups", json={"who": " Ada ", "what": "the signed  contract"})
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["who"] == "Ada" and f["what"] == "the signed contract" and f["nudge_after_days"] == 3
    assert (
        owner.post(
            "/api/follow-ups", json={"who": "x", "what": "y", "nudge_after_days": 0}
        ).status_code
        == 422
    )

    # Too new for a nudge.
    assert not any(s["kind"] == "waiting" for s in owner.get("/api/suggestions").json())
    with app.state.db.session() as db:
        from vero.models import FollowUp

        row = db.get(FollowUp, f["id"])
        assert row is not None
        row.created_at = datetime.now(UTC) - timedelta(days=4)
        db.commit()
    nudge = next(s for s in owner.get("/api/suggestions").json() if s["kind"] == "waiting")
    assert "Still waiting on Ada" in nudge["title"] and "4 days" in nudge["title"]
    assert nudge["action"] == {
        "type": "add_todo",
        "title": "Follow up with Ada about the signed contract",
    }
    owner.post(f"/api/suggestions/{nudge['id']}/accept")
    with app.state.db.session() as db:
        assert db.query(Todo).filter_by(user_id=uid).count() == 1
        # Nothing was sent or queued to send.
        assert db.query(PendingAction).count() == 0

    # In the morning check-in's facts.
    owner.put("/api/reviews/morning", json={"enabled": True, "time": "07:00"})
    with app.state.db.session() as db:
        facts = reviews.gather_morning(db, uid, datetime.now(UTC), "UTC")
    assert "Waiting on other people: 1\n- Ada: the signed contract (4 days)" in facts

    # Done: it leaves the open list and stops nudging.
    r = owner.patch(f"/api/follow-ups/{f['id']}", json={"done": True})
    assert r.json()["done"] is True and r.json()["done_at"]
    assert owner.get("/api/follow-ups").json()[0]["done"] is True
    assert owner.post("/api/account/export").json()["follow_ups"][0]["who"] == "Ada"

    make_user(app, "friend")
    friend = login(app, "friend")
    assert friend.get("/api/follow-ups").json() == []
    assert friend.patch(f"/api/follow-ups/{f['id']}", json={"done": False}).status_code == 404
    assert friend.delete(f"/api/follow-ups/{f['id']}").status_code == 404
    assert owner.delete(f"/api/follow-ups/{f['id']}").status_code == 204
