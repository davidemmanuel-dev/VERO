"""Vero Helper: pairing, job switches, the job queue and the tools."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import BASE, login, make_user
from vero.agent import policy
from vero.agent.tools import devices as tools
from vero.agent.tools.base import ToolContext, ToolError, ToolInputError
from vero.agent.tools.google_tools import account_tools
from vero.models import AuditLog, DeviceAction, User
from vero.services import devices as svc


def _pair(app: FastAPI, owner: TestClient, name: str = "Desk PC") -> str:
    code = owner.post("/api/devices/pairing-code").json()["code"]
    with TestClient(app, base_url=BASE) as helper:  # no cookies, no CSRF token
        r = helper.post("/api/helper/pair", json={"code": code, "name": name})
    assert r.status_code == 200, r.text
    token: str = r.json()["token"]
    assert token.startswith("vh_")
    return token


def _uid(app: FastAPI, username: str = "owner") -> str:
    with app.state.db.session() as db:
        return db.query(User).filter(User.username == username).one().id


def _ctx(app: FastAPI, uid: str) -> ToolContext:
    return ToolContext(uid, "c" * 32, app.state.db, app.state.settings)


def test_pairing_gives_a_key_once_and_only_notify_starts_on(
    app: FastAPI, owner: TestClient
) -> None:
    code = owner.post("/api/devices/pairing-code").json()["code"]
    with TestClient(app, base_url=BASE) as helper:
        ok = helper.post("/api/helper/pair", json={"code": code.lower(), "name": "Desk PC"})
        assert ok.status_code == 200
        again = helper.post("/api/helper/pair", json={"code": code, "name": "Laptop"})
        assert again.status_code == 403  # single use
        wrong = helper.post("/api/helper/pair", json={"code": "AAAA-BBBB-CCCC", "name": "X"})
        assert wrong.status_code == 403
    devices = owner.get("/api/devices").json()["devices"]
    assert [d["name"] for d in devices] == ["Desk PC"]
    assert devices[0]["jobs"] == ["notify"]
    with app.state.db.session() as db:
        actions = {a.action for a in db.query(AuditLog)}
    assert {"device.pair_code", "device.paired", "device.pair_failed"} <= actions


def test_expired_code_is_refused(app: FastAPI, owner: TestClient) -> None:
    from vero.models import DevicePairing

    code = owner.post("/api/devices/pairing-code").json()["code"]
    with app.state.db.session() as db:
        for p in db.query(DevicePairing):
            p.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    with TestClient(app, base_url=BASE) as helper:
        r = helper.post("/api/helper/pair", json={"code": code, "name": "Desk PC"})
    assert r.status_code == 403


def test_helper_calls_need_the_key(app: FastAPI, owner: TestClient) -> None:
    token = _pair(app, owner)
    with TestClient(app, base_url=BASE) as helper:
        assert helper.get("/api/helper/poll").status_code == 401
        bad = {"Authorization": "Bearer vh_nope"}
        assert helper.get("/api/helper/poll", headers=bad).status_code == 401
        owner.patch(f"/api/devices/{owner.get('/api/devices').json()['devices'][0]['id']}",
                    json={"paused": True})  # fmt: skip
        r = helper.get("/api/helper/poll", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200
        assert r.json()["paused"] is True and "action" not in r.json()


def test_disconnect_all_cancels_every_key(app: FastAPI, owner: TestClient) -> None:
    t1, t2 = _pair(app, owner, "Desk PC"), _pair(app, owner, "Laptop")
    assert owner.post("/api/devices/disconnect-all").json() == {"removed": 2}
    with TestClient(app, base_url=BASE) as helper:
        for t in (t1, t2):
            r = helper.get("/api/helper/poll", headers={"Authorization": f"Bearer {t}"})
            assert r.status_code == 401


def test_other_people_cannot_see_or_change_my_devices(app: FastAPI, owner: TestClient) -> None:
    _pair(app, owner)
    did = owner.get("/api/devices").json()["devices"][0]["id"]
    make_user(app, "bob")
    bob = login(app, "bob")
    assert bob.get("/api/devices").json()["devices"] == []
    assert bob.patch(f"/api/devices/{did}", json={"jobs": ["files"]}).status_code == 400
    assert bob.delete(f"/api/devices/{did}").status_code == 404
    assert owner.get("/api/devices").json()["devices"][0]["jobs"] == ["notify"]


def test_settings_validate_jobs_and_the_launch_list(app: FastAPI, owner: TestClient) -> None:
    _pair(app, owner)
    did = owner.get("/api/devices").json()["devices"][0]["id"]
    assert owner.patch(f"/api/devices/{did}", json={"jobs": ["shell"]}).status_code == 400
    for target in ("http://example.com", "file:///c:/x", "javascript:alert(1)", "\\\\srv\\x"):
        r = owner.patch(
            f"/api/devices/{did}", json={"launch_list": [{"name": "X", "target": target}]}
        )
        assert r.status_code == 400, target
    good = [{"name": "Spotify", "target": "spotify"}, {"name": "Mail", "target": "https://m.x"}]
    r = owner.patch(f"/api/devices/{did}", json={"jobs": ["open", "notify"], "launch_list": good})
    assert r.status_code == 200
    assert r.json()["jobs"] == ["notify", "open"]
    # Helper endpoints need no CSRF, but settings still do.
    with TestClient(app, base_url=BASE) as anon:
        assert anon.post("/api/devices/disconnect-all").status_code == 403


def test_tools_follow_the_job_switches(app: FastAPI, owner: TestClient) -> None:
    uid = _uid(app)
    assert not set(account_tools(app.state.db, uid)) & tools.NAMES
    _pair(app, owner)
    assert set(account_tools(app.state.db, uid)) & tools.NAMES == {"pc_notify"}
    did = owner.get("/api/devices").json()["devices"][0]["id"]
    owner.patch(f"/api/devices/{did}", json={"jobs": ["files", "lock"]})
    names = set(account_tools(app.state.db, uid)) & tools.NAMES
    assert names == {"pc_files_list", "pc_files_read", "pc_files_write", "pc_lock"}
    owner.patch(f"/api/devices/{did}", json={"paused": True})
    assert not set(account_tools(app.state.db, uid)) & tools.NAMES


def test_policy_asks_every_time_for_risky_jobs() -> None:
    for spec in (tools.PC_OPEN, tools.PC_LOCK, tools.PC_SCREENSHOT, tools.PC_FILES_WRITE):
        assert spec.always_ask and policy.is_protected(spec)
    assert not policy.is_protected(tools.PC_NOTIFY)
    assert tools.PC_FILES_READ.external_content


@pytest.mark.parametrize(
    "path",
    ["../x.txt", "C:/Windows/x", "a/../../b", "x.txt:secret", ".env", "keys/id_rsa",
     "my passwords.txt", "vault.kdbx", "~/x", "a//b"],
)  # fmt: skip
def test_file_paths_stay_in_the_vero_folder(path: str) -> None:
    with pytest.raises(ToolInputError):
        tools.PC_FILES_READ.validate({"path": path})


def test_a_job_runs_once_the_helper_answers(app: FastAPI, owner: TestClient) -> None:
    token = _pair(app, owner)
    uid = _uid(app)

    async def scenario() -> str:
        call = asyncio.create_task(
            tools.PC_NOTIFY.handler(_ctx(app, uid), tools.NotifyArgs(message="Tea is ready"))
        )
        # The helper's side, through the service (the HTTP poll is tested below).
        for _ in range(50):
            await asyncio.sleep(0.05)
            with app.state.db.session() as db:
                d = svc.device_for_token(db, token)
                assert d is not None
                a = svc.take_next(db, d)
                if a is not None:
                    assert a.job == "notify" and a.args["message"] == "Tea is ready"
                    svc.finish(db, d, a.id, True, "shown")
                    db.commit()
                    break
                db.commit()
        return await call

    assert asyncio.run(scenario()) == "Desk PC: shown"


def test_poll_and_result_over_http(app: FastAPI, owner: TestClient) -> None:
    token = _pair(app, owner)
    with app.state.db.session() as db:
        d = svc.device_for_token(db, token)
        assert d is not None
        a = svc.queue(db, d, "notify", {"title": "Vero", "message": "hi"})
        aid = a.id
        db.commit()
    h = {"Authorization": f"Bearer {token}"}
    with TestClient(app, base_url=BASE) as helper:
        assert helper.get("/api/helper/poll?wait=0", headers=h).json()["action"]["id"] == aid
        r = helper.get("/api/helper/poll?wait=0", headers=h).json()
        assert "action" not in r  # handed out once
        with app.state.db.session() as db:
            db.get(DeviceAction, aid).status = "queued"
            db.commit()
        r = helper.get("/api/helper/poll", headers=h).json()
        assert r["action"] == {
            "id": aid,
            "job": "notify",
            "args": {"title": "Vero", "message": "hi"},
        }
        ok = helper.post("/api/helper/result", headers=h, json={"action_id": aid, "ok": True})
        assert ok.status_code == 204
        twice = helper.post("/api/helper/result", headers=h, json={"action_id": aid, "ok": True})
        assert twice.status_code == 404
    assert owner.get("/api/devices").json()["recent"][0]["status"] == "done"


def test_unanswered_jobs_expire_and_never_run_later(app: FastAPI, owner: TestClient) -> None:
    token = _pair(app, owner)
    uid = _uid(app)

    async def scenario() -> None:
        with app.state.db.session() as db:
            d = svc.pick(db, uid, "notify", None)
            a = svc.queue(db, d, "notify", {"message": "x"})
            aid = a.id
            db.commit()
        done = await svc.wait_for(app.state.db, aid, limit=0.2, interval=0.05)
        assert done.status == "expired"

    asyncio.run(scenario())
    with app.state.db.session() as db:
        d = svc.device_for_token(db, token)
        assert d is not None
        old = DeviceAction(user_id=uid, device_id=d.id, job="notify", args={})
        old.created_at = datetime.now(UTC) - timedelta(minutes=5)
        db.add(old)
        db.commit()
        assert svc.take_next(db, d) is None  # too old: expired, not sent


def test_open_only_starts_what_is_on_the_list(app: FastAPI, owner: TestClient) -> None:
    _pair(app, owner)
    did = owner.get("/api/devices").json()["devices"][0]["id"]
    owner.patch(
        f"/api/devices/{did}",
        json={"jobs": ["open"], "launch_list": [{"name": "Notepad", "target": "notepad"}]},
    )
    with pytest.raises(ToolError, match="isn't on Desk PC's list"):
        asyncio.run(tools.PC_OPEN.handler(_ctx(app, _uid(app)), tools.OpenArgs(name="cmd")))


def test_switched_off_job_is_refused(app: FastAPI, owner: TestClient) -> None:
    _pair(app, owner)
    with pytest.raises(ToolError, match="No paired PC allows"):
        asyncio.run(tools.PC_LOCK.handler(_ctx(app, _uid(app)), tools.DeviceOnly()))


def test_a_waiting_pc_approval_sends_a_nudge(app: FastAPI, owner: TestClient) -> None:
    from vero.agent.approvals import ApprovalBroker
    from vero.models import Notification

    uid = _uid(app)
    broker = ApprovalBroker()
    nudger = svc.ApprovalNudger(app.state.db, app.state.notify, after=0.05)
    broker.listeners.append(nudger.on_pending)

    async def scenario() -> None:
        broker.create(uid, "c" * 32, "pc_lock", {})
        broker.create(uid, "c" * 32, "notes_create", {"title": "x"})  # not a PC job
        await asyncio.sleep(0.3)

    asyncio.run(scenario())
    with app.state.db.session() as db:
        notes = list(db.query(Notification).filter(Notification.user_id == uid))
    assert [n.title for n in notes] == ["Vero is waiting for your OK"]
    assert "lock a PC" in notes[0].body and notes[0].link == f"/?chat={'c' * 32}"


def test_trusted_mode_still_asks_for_pc_jobs_but_a_rule_can_allow() -> None:
    from vero.agent.permissions import Rule, evaluate

    for spec in (tools.PC_NOTIFY, tools.PC_MEDIA):
        d = evaluate(spec.name, spec.risk, {}, mode="trusted", rules=[], hook_effects=[])
        assert policy.apply(d, spec, {"pc_notify": "allow"}, tainted=False).effect == "ask"
        rule = Rule(tool=spec.name, effect="allow")
        d = evaluate(spec.name, spec.risk, {}, mode="ask", rules=[rule], hook_effects=[])
        assert policy.apply(d, spec, {}, tainted=False).effect == "allow"
