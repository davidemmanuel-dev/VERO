"""Scheduled tasks: create and keep them, run them when due, retry failures, record runs,
and carry out actions only after the user approves them.

Runs are unattended (agent/runtime.py): reading tools work, everything else becomes a
PendingAction. Each task has its own chat, so every run's reply is kept and can be read
or continued like any chat.

Claiming a due task is one UPDATE ... WHERE next_run_at = <the time read>, so even with
several API processes a run starts once.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from vero.agent.permissions import MODES, Mode, Rule, evaluate
from vero.agent.runtime import TOOL_TIMEOUT, Unattended, urls_in
from vero.agent.tools.base import ToolContext, ToolError, ToolInputError
from vero.agent.tools.devices import BY_JOB as DEVICE_TOOLS
from vero.agent.tools.google_tools import BY_SERVICE, account_tools
from vero.agent.tools.phone import PHONE_MESSAGES
from vero.agent.tools.registry import MEMORY_TOOL_NAMES, tools_for_chat
from vero.config import Settings
from vero.db import Database
from vero.models import (
    Conversation,
    Device,
    FollowUp,
    PendingAction,
    PermissionRule,
    ScheduledTask,
    TaskRun,
    User,
    Watcher,
    utcnow,
)
from vero.security.redact import redact
from vero.services.audit import audit
from vero.services.phone import OVERNIGHT, has_phone
from vero.services.phone import lines as message_lines
from vero.services.schedule import (
    Schedule,
    ScheduleError,
    parse_schedule,
    split_request,
    zone,
)

if TYPE_CHECKING:
    from vero.notify.service import NotifyService
    from vero.services.reviews import CalEvent


if TYPE_CHECKING:
    from vero.services.chat import ChatService

log = logging.getLogger("vero.tasks")

MAX_TASKS = 25
MAX_PROMPT = 4000
MAX_RETRIES = 2  # after the first failure: two more tries, then wait for the next time
RETRY_BASE = timedelta(minutes=2)
POLL_SECONDS = 20.0
RUN_TIMEOUT = 600.0
OUTPUT_CHARS = 20000
# How often Vero looks for replies, only for people with a "when they reply" task armed.
REPLY_CHECK = timedelta(minutes=30)
EVENTS = ("reply", "watcher")


class TaskError(ValueError):
    pass


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def schedule_of(t: ScheduledTask) -> Schedule:
    return Schedule(t.kind, cron=t.cron, run_at=_aware(t.run_at), text=t.schedule_text)


# -- create / change ---------------------------------------------------------------------
@dataclass
class TaskInput:
    schedule: str
    prompt: str
    timezone: str
    name: str | None = None
    tools: list[str] | None = None
    model: str | None = None
    private: bool = False
    # Instead of a schedule: run when this happens, {"type": "reply" | "watcher", "id": …,
    # "repeat": bool}.
    when: dict[str, Any] | None = None


NO_LOCAL_MODEL = "Private needs a local model, and none is set up on this server."


def from_request(text: str, timezone: str) -> TaskInput:
    """'every weekday at 7am, brief me on my calendar' → schedule + prompt."""
    when, what = split_request(text)
    return TaskInput(schedule=when, prompt=what, timezone=timezone)


def _name(prompt: str) -> str:
    words = prompt.split()
    name = " ".join(words[:7])
    return (name[:1].upper() + name[1:])[:120] + ("…" if len(words) > 7 else "")


def account_tools_of(db: Session, user_id: str) -> dict[str, Any]:
    from vero.integrations.google import get_account, services_of

    account = get_account(db, user_id)
    scopes = list(account.scopes or []) if account is not None else []
    tools: dict[str, Any] = {
        t.name: t for svc in services_of(scopes) for t in BY_SERVICE.get(svc, ())
    }
    devices = db.scalars(select(Device).where(Device.user_id == user_id, Device.paused.is_(False)))
    for job in {j for d in devices for j in d.jobs}:
        tools.update({t.name: t for t in DEVICE_TOOLS.get(job, ())})
    if has_phone(db, user_id):
        tools[PHONE_MESSAGES.name] = PHONE_MESSAGES
    return tools


def _event(db: Session, user_id: str, when: dict[str, Any], *, new: bool) -> Schedule:
    """Checks what a "when …" task waits for (yours, and still able to happen)."""
    from vero.services.followups import valid_email

    typ, ref = when.get("type"), str(when.get("id") or "")
    if typ == "reply":
        f = db.get(FollowUp, ref)
        if f is None or f.user_id != user_id:
            raise TaskError("That follow-up wasn't found.")
        if new and not (f.email and valid_email(f.email)):
            raise TaskError("Add their email address first, so Vero can notice a reply.")
        if new and (f.done or f.replied_at is not None):
            raise TaskError(f"{f.who} has already replied, or the follow-up is closed.")
        return Schedule("event", text=f"When {f.who} replies"[:200])
    if typ == "watcher":
        w = db.get(Watcher, ref)
        if w is None or w.user_id != user_id:
            raise TaskError("That watcher wasn't found.")
        return Schedule("event", text=f"When {w.name} changes"[:200])
    raise TaskError("A task can wait for a reply or a watched page.")


def _check(
    db: Session,
    settings: Settings,
    user: User,
    data: TaskInput,
    local_model: str | None,
    *,
    new: bool = True,
) -> Schedule:
    if data.private and local_model is None:
        raise TaskError(NO_LOCAL_MODEL)
    prompt = data.prompt.strip()
    if not prompt:
        raise TaskError("Say what Vero should do.")
    if len(prompt) > MAX_PROMPT:
        raise TaskError(f"Keep the task under {MAX_PROMPT} characters.")
    if redact(prompt) != prompt:
        raise TaskError("A task can't contain passwords or keys.")
    if data.when is not None:
        sched = _event(db, user.id, data.when, new=new)
    else:
        try:
            sched = parse_schedule(data.schedule, data.timezone)
        except ScheduleError as exc:
            raise TaskError(str(exc)) from None
    if data.private:  # a local model has no tools, and a private task has no cloud model
        data.tools, data.model = [], None
    offered = tools_for_chat(settings, None, account_tools_of(db, user.id))
    unknown = [t for t in data.tools or [] if t not in offered]
    if unknown:
        raise TaskError(f"These tools aren't available: {', '.join(unknown)}")
    return sched


def create_task(
    db: Session,
    settings: Settings,
    user: User,
    data: TaskInput,
    *,
    local_model: str | None = None,
) -> ScheduledTask:
    """`local_model`: the model private tasks would use (None: there is none)."""
    count = len(list(db.scalars(select(ScheduledTask.id).where(ScheduledTask.user_id == user.id))))
    if count >= MAX_TASKS:
        raise TaskError(f"You can have up to {MAX_TASKS} scheduled tasks.")
    sched = _check(db, settings, user, data, local_model)
    now = datetime.now(UTC)
    trigger = None
    if data.when is not None:  # waits, with no time, until what it's for happens
        data.schedule = sched.text
        repeat = bool(data.when.get("repeat")) and data.when.get("type") == "watcher"
        trigger = {"type": data.when["type"], "id": str(data.when["id"]), "repeat": repeat}
    t = ScheduledTask(
        user_id=user.id,
        name=(data.name or "").strip()[:120] or _name(data.prompt.strip()),
        prompt=data.prompt.strip(),
        kind=sched.kind,
        schedule_text=data.schedule.strip()[:200],
        cron=sched.cron,
        run_at=sched.run_at,
        timezone=data.timezone,
        tools=list(data.tools or []),
        model=data.model,
        private=data.private,
        enabled=True,
        trigger=trigger,
        next_run_at=sched.next_after(now, zone(data.timezone)),
    )
    db.add(t)
    db.flush()
    audit(
        db,
        user.id,
        "task.created",
        task=t.id,
        schedule=t.schedule_text,
        event=(trigger or {}).get("type"),
        tools=len(t.tools),
        private=t.private,
    )
    return t


def update_task(
    db: Session,
    settings: Settings,
    user: User,
    t: ScheduledTask,
    changes: dict[str, Any],
    *,
    local_model: str | None = None,
) -> ScheduledTask:
    if t.review and any(k in changes for k in ("prompt", "tools", "model", "private")):
        raise TaskError("Change a review in its review settings.")
    private = changes["private"] if changes.get("private") is not None else t.private
    event = t.kind == "event"
    if event and changes.get("schedule") and changes["schedule"] != t.schedule_text:
        raise TaskError("This task runs when something happens. Make a new one for a schedule.")
    data = TaskInput(
        schedule=changes.get("schedule") or t.schedule_text,
        prompt=changes.get("prompt") or t.prompt,
        timezone=changes.get("timezone") or t.timezone,
        name=changes.get("name") or t.name,
        tools=changes["tools"] if changes.get("tools") is not None else list(t.tools or []),
        model=changes.get("model", t.model),
        private=bool(private),
        when=dict(t.trigger or {}) if event else None,
    )
    # Turning Private off needs no local model; keeping or turning it on does.
    sched = _check(db, settings, user, data, local_model, new=False)
    t.name, t.prompt, t.timezone = data.name or t.name, data.prompt.strip(), data.timezone
    t.kind, t.cron, t.run_at = sched.kind, sched.cron, sched.run_at
    t.schedule_text = (sched.text if event else data.schedule.strip())[:200]
    t.tools, t.model = list(data.tools or []), data.model
    t.private = data.private
    if "enabled" in changes and changes["enabled"] is not None:
        t.enabled = bool(changes["enabled"])
    t.retries = 0
    if event:  # keeps waiting (or a run that's due stays due)
        t.next_run_at = t.next_run_at if t.enabled else None
    else:
        t.next_run_at = sched.next_after(datetime.now(UTC), zone(t.timezone)) if t.enabled else None
    if t.enabled and t.next_run_at is None and not event:
        raise TaskError("That time has already passed.")
    audit(db, user.id, "task.updated", task=t.id, enabled=t.enabled, private=t.private)
    return t


def get_task(db: Session, user_id: str, tid: str) -> ScheduledTask | None:
    t = db.get(ScheduledTask, tid)
    return t if t is not None and t.user_id == user_id else None


def list_tasks(db: Session, user_id: str) -> list[ScheduledTask]:
    return list(
        db.scalars(
            select(ScheduledTask)
            .where(ScheduledTask.user_id == user_id)
            .order_by(ScheduledTask.created_at)
        )
    )


def list_runs(db: Session, user_id: str, task_id: str, limit: int = 30) -> list[TaskRun]:
    return list(
        db.scalars(
            select(TaskRun)
            .where(TaskRun.user_id == user_id, TaskRun.task_id == task_id)
            .order_by(TaskRun.started_at.desc())
            .limit(limit)
        )
    )


def list_actions(db: Session, user_id: str, status: str | None = "pending") -> list[PendingAction]:
    q = select(PendingAction).where(PendingAction.user_id == user_id)
    if status:
        q = q.where(PendingAction.status == status)
    return list(db.scalars(q.order_by(PendingAction.created_at.desc()).limit(100)))


def _after_run(t: ScheduledTask, ok: bool, now: datetime, trigger: str = "schedule") -> None:
    """When the task runs next: retry soon after a failure, else at its next time."""
    if not ok and t.retries < MAX_RETRIES:
        t.retries += 1
        t.next_run_at = now + RETRY_BASE * (2 ** (t.retries - 1))
        return
    t.retries = 0
    if t.kind == "event":
        # Waits for the next time it happens (already set if it happened during the run);
        # a once-only one is done after the run it was waiting for.
        if trigger != "manual" and not (t.trigger or {}).get("repeat"):
            t.enabled, t.next_run_at = False, None
        return
    # A one-time task is finished once its run ends (done, or out of retries).
    nxt = None if t.kind == "once" else schedule_of(t).next_after(now, zone(t.timezone))
    t.next_run_at = nxt
    if nxt is None:  # a one-time task that has run (or given up)
        t.enabled = False


# -- events ------------------------------------------------------------------------------------
def _waiting(db: Session, user_id: str | None, typ: str, ref: str | None) -> list[ScheduledTask]:
    q = select(ScheduledTask).where(ScheduledTask.kind == "event", ScheduledTask.enabled.is_(True))
    if user_id is not None:
        q = q.where(ScheduledTask.user_id == user_id)
    return [
        t
        for t in db.scalars(q)
        if (t.trigger or {}).get("type") == typ
        and (ref is None or (t.trigger or {}).get("id") == ref)
    ]


def fire_event(db: Session, user_id: str, typ: str, ref: str) -> int:
    """Something a task waits for happened: it runs on the scheduler's next pass (as any
    run: reading only, and anything that acts waits for approval). Nothing from the event
    goes into the task's prompt. Returns how many tasks are now due."""
    n = 0
    for t in _waiting(db, user_id, typ, ref):
        if t.next_run_at is None:
            t.next_run_at = datetime.now(UTC)
            audit(db, user_id, "task.fired", task=t.id, event=typ)
            n += 1
    return n


def disarm(db: Session, user_id: str, typ: str, ref: str) -> None:
    """What a task waits for is gone (deleted, or a follow-up closed): it stops waiting."""
    for t in _waiting(db, user_id, typ, ref):
        t.enabled, t.next_run_at = False, None
        audit(db, user_id, "task.disarmed", task=t.id, event=typ)


def reply_waiters(db: Session) -> set[str]:
    """Users with a "when they reply" task waiting, or an open urgent follow-up with an
    address: only they get the regular check."""
    urgent = db.scalars(
        select(FollowUp.user_id).where(
            FollowUp.urgent.is_(True),
            FollowUp.done.is_(False),
            FollowUp.replied_at.is_(None),
            FollowUp.email.is_not(None),
        )
    )
    return {t.user_id for t in _waiting(db, None, "reply", None)} | set(urgent)


# -- running -------------------------------------------------------------------------------
class TaskRunner:
    def __init__(self, db: Database, settings: Settings, chat: ChatService) -> None:
        self.db = db
        self.settings = settings
        self.chat = chat
        self._running: set[str] = set()
        self.notifier: NotifyService | None = None  # set by the app (notify/service.py)
        self._tasks: set[asyncio.Task[Any]] = set()
        self._replies_checked: datetime | None = None

    def due(self, now: datetime | None = None) -> list[tuple[str, datetime]]:
        now = now or datetime.now(UTC)
        with self.db.session() as db:
            rows = db.execute(
                select(ScheduledTask.id, ScheduledTask.next_run_at).where(
                    ScheduledTask.enabled.is_(True),
                    ScheduledTask.next_run_at.is_not(None),
                    ScheduledTask.next_run_at <= now,
                )
            ).all()
        return [(r[0], r[1]) for r in rows if r[1] is not None]

    def claim(self, task_id: str, seen: datetime) -> bool:
        """Takes a due task for this process: only one claimant sees its row change."""
        with self.db.session() as db:
            res = db.execute(
                update(ScheduledTask)
                .where(ScheduledTask.id == task_id, ScheduledTask.next_run_at == seen)
                .values(next_run_at=None)
            )
            db.commit()
            return bool(res.rowcount)  # type: ignore[attr-defined]

    async def tick(self, now: datetime | None = None) -> list[str]:
        """Starts every due task once; returns their ids."""
        started = []
        for tid, seen in self.due(now):
            if tid in self._running or not self.claim(tid, seen):
                continue
            with self.db.session() as db:
                t = db.get(ScheduledTask, tid)
                trigger = (
                    "retry"
                    if t is not None and t.retries
                    else "event"
                    if t is not None and t.kind == "event"
                    else "schedule"
                )
            started.append(tid)
            job = asyncio.create_task(self.run(tid, trigger))
            self._tasks.add(job)
            job.add_done_callback(self._tasks.discard)
        return started

    async def check_replies(self, now: datetime | None = None) -> list[str]:
        """Every REPLY_CHECK: looks for replies (metadata only, never opened), for users
        with a "when they reply" task waiting. Returns the users checked."""
        from vero.services.followups import check_replies

        now = now or datetime.now(UTC)
        if self._replies_checked is not None and now - self._replies_checked < REPLY_CHECK:
            return []
        self._replies_checked = now
        with self.db.session() as db:
            users = sorted(reply_waiters(db))
        for uid in users:
            await check_replies(
                self.db,
                self.settings,
                uid,
                transport=self.chat.tool_context_overrides.get("google_transport"),
                notifier=self.notifier,
            )
        return users

    async def loop(self) -> None:
        while True:
            try:
                await self.check_replies()
            except Exception:
                log.exception("reply check failed")
            try:
                await self.tick()
            except Exception:
                log.exception("scheduler tick failed")
            await asyncio.sleep(POLL_SECONDS)

    def _conversation(self, db: Session, t: ScheduledTask) -> str:
        conv = db.get(Conversation, t.conversation_id) if t.conversation_id else None
        # A chat is never switched between private and not: a new one when the task was.
        if conv is None or conv.user_id != t.user_id or conv.private != t.private:
            model = t.model or self.settings.default_model
            if t.private:
                # No local model: the chat still is private, so the run fails rather
                # than fall back to the cloud (ChatService refuses it).
                model = self.chat.registry.private_model(self.settings.private_model) or model
            conv = Conversation(
                user_id=t.user_id,
                model=model,
                title=f"Scheduled: {t.name}"[:200],
                title_generated=True,
                mode="think",
                private=t.private,
            )
            db.add(conv)
            db.flush()
            t.conversation_id = conv.id
        return conv.id

    async def run(self, task_id: str, trigger: str = "schedule") -> str | None:
        """One run of a task. Returns the run id (None if the task is gone or busy)."""
        if task_id in self._running:
            return None
        self._running.add(task_id)
        try:
            return await self._run(task_id, trigger)
        finally:
            self._running.discard(task_id)

    async def _run(self, task_id: str, trigger: str) -> str | None:
        calendar: list[CalEvent] | None = None
        inbox: list[str] | None = None
        messages: list[str] | None = None
        with self.db.session() as db:
            peek = db.get(ScheduledTask, task_id)
            morning = peek is not None and peek.review == "morning"
            uid, tz = (peek.user_id, peek.timezone) if peek is not None else ("", "UTC")
            owner = db.get(User, uid) if morning else None
            want_inbox = bool(owner and self.chat.prefs.value(db, owner, "review.inbox"))
            if owner and self.chat.prefs.value(db, owner, "review.phone") and has_phone(db, uid):
                since = datetime.now(UTC) - OVERNIGHT
                messages = message_lines(db, uid, since, zone(tz))
        if morning:  # today's events, read before the run (read-only; None if not connected)
            from vero.services.followups import check_replies
            from vero.services.reviews import calendar_today, inbox_today

            # Has anyone you're waiting on emailed since? (counted, never opened)
            await check_replies(
                self.db,
                self.settings,
                uid,
                transport=self.chat.tool_context_overrides.get("google_transport"),
                notifier=self.notifier,
            )

            calendar = await calendar_today(
                self.db,
                self.settings,
                uid,
                tz,
                transport=self.chat.tool_context_overrides.get("google_transport"),
            )
            if want_inbox:  # opted in: senders and subjects only, never a message body
                inbox = await inbox_today(
                    self.db,
                    self.settings,
                    uid,
                    transport=self.chat.tool_context_overrides.get("google_transport"),
                )
        with self.db.session() as db:
            t = db.get(ScheduledTask, task_id)
            if t is None:
                return None
            cid = self._conversation(db, t)
            run = TaskRun(
                task_id=t.id,
                user_id=t.user_id,
                trigger=trigger,
                attempt=t.retries + 1 if trigger == "retry" else 1,
                status="running",
            )
            db.add(run)
            db.commit()
            run_id, user_id, model = run.id, t.user_id, t.model
            unattended = Unattended(t.id, run_id, allowed_urls=urls_in(t.prompt))
            only: list[str] | None
            if t.review:  # facts from the database; the model only writes, with no tools
                from vero.services.reviews import build_prompt

                prompt = build_prompt(
                    db, t, datetime.now(UTC), calendar=calendar, inbox=inbox, messages=messages
                )
                only = []
            else:
                local = datetime.now(UTC).astimezone(zone(t.timezone))
                prompt = (
                    f'Scheduled run of the task "{t.name}" at {local:%A %d %B %Y, %H:%M} '
                    f"({t.timezone}). The user isn't watching: reading tools work, and anything "
                    f"that would act is saved for their approval instead.\n\n{t.prompt}"
                )
                if t.kind == "event" and trigger != "manual":  # the user's own words only
                    prompt = f"It runs now because of: {t.schedule_text}.\n\n" + prompt
                only = [] if t.private else (list(t.tools or []) or None)
        parts: list[str] = []
        error: str | None = None
        cost: float | None = None
        message_id: int | None = None
        try:
            gen = await self.chat.run_turn(
                user_id, cid, prompt, model, unattended=unattended, only_tools=only
            )

            async def consume() -> None:
                nonlocal error, cost, message_id
                async for ev in gen:
                    if ev["event"] == "delta":
                        parts.append(ev["data"]["text"])
                    elif ev["event"] == "checked":
                        parts[:] = [ev["data"]["text"]]
                    elif ev["event"] == "done":
                        cost = ev["data"].get("cost_usd")
                        message_id = ev["data"].get("message_id")
                    elif ev["event"] == "error":
                        error = str(ev["data"].get("message") or "failed")

            await asyncio.wait_for(consume(), timeout=RUN_TIMEOUT)
        except TimeoutError:
            error = "The run took too long and was stopped."
        except Exception as exc:
            error = str(exc)[:300] or type(exc).__name__
        now = datetime.now(UTC)
        ok = error is None
        with self.db.session() as db:
            done = db.get(TaskRun, run_id)
            t = db.get(ScheduledTask, task_id)
            if done is not None:
                run = done
                run.status = "ok" if ok else "error"
                run.output = "".join(parts)[:OUTPUT_CHARS]
                run.error = error[:500] if error else None
                run.cost_usd = cost
                run.actions = len(unattended.queued)
                run.message_id = message_id
                run.finished_at = now
            if t is not None and self.notifier is not None and trigger != "manual":
                self.notifier.task_ran(db, t, ok, len(unattended.queued), "".join(parts))
            if t is not None:
                t.last_run_at = now
                if trigger != "manual" or not ok:
                    _after_run(t, ok, now, trigger)
                elif t.next_run_at is None and t.enabled:
                    t.next_run_at = schedule_of(t).next_after(now, zone(t.timezone))
            audit(
                db,
                user_id,
                "task.ran",
                task=task_id,
                run=run_id,
                trigger=trigger,
                ok=ok,
                actions=len(unattended.queued),
                cost_usd=cost,
            )
            db.commit()
        return run_id


# -- approving queued actions -------------------------------------------------------------
async def carry_out(chat: ChatService, user_id: str, action_id: str) -> PendingAction:
    """The user approved: run the tool once, under the permissions and hooks as they are
    now (a deny rule or hook added since still blocks it)."""
    settings = chat.settings
    with chat.db.session() as db:
        a = db.get(PendingAction, action_id)
        if a is None or a.user_id != user_id:
            raise TaskError("No such action.")
        if a.status != "pending":
            raise TaskError("This action was already decided.")
        user = db.get(User, user_id)
        connected = chat.mcp.specs_for(user.role if user else None) if chat.mcp else {}
        connected = {**connected, **account_tools(chat.db, user_id)}
        tools = tools_for_chat(settings, None, connected)
        memory_on = settings.enable_memory and bool(
            user and chat.prefs.value(db, user, "memory.enabled")
        )
        if not memory_on:
            tools = {n: t for n, t in tools.items() if n not in MEMORY_TOOL_NAMES}
        spec = tools.get(a.tool)
        chosen = chat.prefs.value(db, user, "tools.permission_mode") if user else "ask"
        mode: Mode = chosen if chosen in MODES else "ask"
        rules = [
            Rule(effect=r.effect, tool=r.tool, domain=r.domain)  # type: ignore[arg-type]
            for r in db.scalars(select(PermissionRule).where(PermissionRule.user_id == user_id))
        ]
        tool, args, cid = a.tool, dict(a.input), a.conversation_id
        # Claim it, so a second click can't run it twice.
        a.status = "running"
        db.commit()
    result, status = "", "done"
    if spec is None:
        result, status = "This tool is no longer available.", "failed"
    else:
        effects = await chat.hooks.run_pre_tool(tool, args)
        d = evaluate(tool, spec.risk, args, mode=mode, rules=rules, hook_effects=effects)
        if d.effect == "deny":
            result, status = f"Not allowed now: {d.reason or 'blocked by your settings'}.", "failed"
        else:
            ctx = ToolContext(
                user_id=user_id,
                conversation_id=cid or "",
                db=chat.db,
                settings=settings,
                **chat.tool_context_overrides,
            )
            ctx.extra.setdefault("knowledge", chat.knowledge)
            try:
                parsed = spec.validate(args)
                result = await asyncio.wait_for(spec.handler(ctx, parsed), timeout=TOOL_TIMEOUT)
            except (ToolError, ToolInputError) as exc:
                result, status = str(exc), "failed"
            except TimeoutError:
                result, status = "The tool timed out.", "failed"
            except Exception:
                log.exception("approved action %s failed", action_id)
                result, status = "The tool failed unexpectedly.", "failed"
            result = await chat.hooks.run_post_tool(tool, args, result)
    with chat.db.session() as db:
        a2 = db.get(PendingAction, action_id)
        assert a2 is not None
        a2.status = status
        a2.result = redact(result)[:4000]
        a2.decided_at = utcnow()
        audit(db, user_id, f"action.{'approved' if status == 'done' else 'failed'}",
              pending=action_id, tool=tool)  # fmt: skip
        db.commit()
        db.refresh(a2)
        return a2


def deny_action(db: Session, user_id: str, action_id: str) -> PendingAction:
    a = db.get(PendingAction, action_id)
    if a is None or a.user_id != user_id:
        raise TaskError("No such action.")
    if a.status != "pending":
        raise TaskError("This action was already decided.")
    a.status = "denied"
    a.decided_at = utcnow()
    audit(db, user_id, "action.denied", pending=action_id, tool=a.tool)
    return a
