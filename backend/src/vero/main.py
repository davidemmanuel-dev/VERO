"""FastAPI app factory."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vero.agent.hook_config import build_hooks
from vero.api import (
    account,
    admin,
    artifacts,
    auth,
    chats,
    chief,
    devices,
    extensions,
    graph,
    integrations,
    knowledge,
    memory,
    models_api,
    notifications,
    presets,
    remote_approval,
    security_api,
    settings_api,
    shares,
    sync,
    tasks,
    telegram,
    tools_api,
    usage,
    voice,
    watchers,
)
from vero.config import Settings, get_settings
from vero.db import Database
from vero.knowledge.embeddings import embedder_for
from vero.knowledge.service import KnowledgeService
from vero.knowledge.uploads import UploadSessions
from vero.mcp.manager import McpManager
from vero.migrate import upgrade_to_head
from vero.models import User
from vero.notify.service import NotifyService
from vero.providers.registry import ProviderRegistry, build_registry
from vero.security.crypto import load_secret_box
from vero.security.csrf import CSRFMiddleware
from vero.security.headers import SecurityHeadersMiddleware
from vero.security.ratelimit import DbRateLimiter
from vero.security.redact import install_log_redaction
from vero.services import alerts, backup
from vero.services import devices as devices_svc
from vero.services import remote_approval as remote_approval_svc
from vero.services.accounts import issue_setup_token
from vero.services.audit import audit
from vero.services.chat import ChatService
from vero.services.remote_approval import RemoteApprovalService
from vero.services.replies import ReplyHub
from vero.services.sync import SyncRunner
from vero.services.tasks import TaskRunner
from vero.services.telegram import TelegramService
from vero.services.telegram import polling as telegram_polling
from vero.services.temporary import SWEEP_SECONDS, purge_expired_chats
from vero.services.usage import Budget, Meter
from vero.services.watchers import WatchRunner
from vero.voice import build_voice

HOOKS_WATCH_SECONDS = 3.0


async def _sweep_temporary_chats(app: FastAPI) -> None:
    """Erase expired temporary chats now and every SWEEP_SECONDS."""
    log = logging.getLogger("vero")
    while True:
        try:
            await asyncio.to_thread(
                purge_expired_chats,
                app.state.db,
                app.state.settings,
                app.state.knowledge,
                frozenset(app.state.chat.busy_conversations()),
            )
        except Exception:
            log.exception("temporary chat sweep failed")
        await asyncio.sleep(SWEEP_SECONDS)


def reload_hooks(app: FastAPI) -> None:
    """Rebuild the hooks from the file. Replies already running keep the hooks they began
    with; the next message uses the new ones."""
    settings = app.state.settings
    hooks, app.state.hooks_status = build_hooks(settings.hooks_config_path, app.state.db)
    app.state.chat.hooks = hooks
    app.state.hooks_signature = _signature(settings.hooks_config_path)


def _signature(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


async def _watch_hooks(app: FastAPI) -> None:
    """Apply edits to hooks.json within a few seconds, without a restart."""
    log = logging.getLogger("vero.hooks")
    path = app.state.settings.hooks_config_path
    while True:
        await asyncio.sleep(HOOKS_WATCH_SECONDS)
        if _signature(path) != app.state.hooks_signature:
            try:
                reload_hooks(app)
                log.info("hooks file reloaded")
            except Exception:
                log.exception("reloading the hooks file failed")


def _budget_alert(notify: NotifyService) -> Callable[[Session, str, Budget], None]:
    """Tells the owner and admins when the month's spend crosses the warning line or the
    budget (and writes it to the audit log)."""

    def alert(db: Session, state: str, b: Budget) -> None:
        if state == "over":
            what = "stopped" if b.action == "stop" else "moved to the cheapest model"
            title = f"Model budget used up: ${b.spent:.2f} of ${b.cap:.2f}"
            body = f"Model calls are {what} until the 1st or until the budget is raised."
        else:
            title = f"Model spend at {b.percent:.0f}% of this month's budget"
            body = f"${b.spent:.2f} of ${b.cap:.2f} spent."
        for uid in list(db.scalars(select(User.id).where(User.role.in_(("owner", "admin"))))):
            level = "important" if state == "over" else "normal"
            notify.notify(db, uid, "budget", title, body, link="/?panel=usage", level=level)
        audit(db, None, f"budget.{state}", spent_usd=round(b.spent, 2), cap_usd=b.cap)

    return alert


def _spend_alert(notify: NotifyService, settings: Settings) -> Callable[[Session], None]:
    """After each recorded call: tell the owner and admins when today's spend is unusual."""

    def check(db: Session) -> None:
        alerts.check_spend(
            db,
            lambda d, uid, title, body, link: notify.notify(
                d, uid, "security", title, body, link=link, level="important"
            ),
            settings,
        )

    return check


def _backup_report(db: Database, notify: NotifyService) -> Callable[[str, dict[str, object]], None]:
    """Scheduled backups: audit each one; tell the owner and admins when one fails."""

    def report(action: str, detail: dict[str, object]) -> None:
        with db.session() as s:
            audit(s, None, action, **detail)
            if action == "backup.failed":
                for uid in alerts.admin_ids(s):
                    notify.notify(
                        s,
                        uid,
                        "security",
                        "Scheduled backup failed",
                        "Vero couldn't write tonight's encrypted backup. The server log has the "
                        "details; run `vero backup` to try again.",
                        link="/?panel=settings",
                        level="important",
                    )
            s.commit()

    return report


def create_app(
    settings: Settings | None = None, registry: ProviderRegistry | None = None
) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    install_log_redaction()
    # httpx logs every request URL at INFO, and Telegram's URLs hold the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.resolved_database_url)
    upgrade_to_head(settings.resolved_database_url)
    registry = registry or build_registry(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Files whose processing was interrupted by a restart are picked up again.
        app.state.knowledge.resume_pending()
        sweeper = asyncio.create_task(_sweep_temporary_chats(app))
        await app.state.mcp.start()
        hooks_watcher = asyncio.create_task(_watch_hooks(app))
        loops = (
            [
                asyncio.create_task(app.state.tasks.loop()),
                asyncio.create_task(app.state.watchers.loop()),
                asyncio.create_task(app.state.sync.loop()),
                asyncio.create_task(app.state.notify.loop()),
            ]
            if settings.enable_scheduler
            else []
        )
        if settings.enable_scheduler and settings.backup_key is not None:
            report = _backup_report(db, app.state.notify)
            loops.append(asyncio.create_task(backup.loop(settings, report)))
        if telegram_polling(settings):
            loops.append(asyncio.create_task(app.state.telegram.poll_loop()))
        yield
        for job in loops:
            job.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await job
        await app.state.mcp.stop()
        hooks_watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await hooks_watcher
        sweeper.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sweeper
        await app.state.replies.shutdown()  # each reply in progress keeps what it has
        await app.state.chat.wait_for_background()
        await app.state.knowledge.wait_idle()
        db.engine.dispose()

    app = FastAPI(
        title="Vero API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.db = db
    app.state.registry = registry
    # Every model call is recorded and checked against the monthly budget.
    app.state.meter = registry.meter = Meter(db, settings)
    app.state.knowledge = KnowledgeService(db, settings, embedder_for(settings))
    app.state.uploads = UploadSessions(settings.uploads_dir)
    app.state.secret_box = load_secret_box(settings)
    hooks, app.state.hooks_status = build_hooks(settings.hooks_config_path, db)
    app.state.hooks_signature = _signature(settings.hooks_config_path)
    app.state.mcp = McpManager(settings, db, box=app.state.secret_box, registry=registry)
    # Replies run as background jobs a dropped connection can pick up again.
    app.state.replies = ReplyHub()
    app.state.chat = ChatService(
        db, registry, settings, hooks=hooks, knowledge=app.state.knowledge, mcp=app.state.mcp
    )
    app.state.prefs = app.state.chat.prefs
    app.state.tasks = TaskRunner(db, settings, app.state.chat)
    app.state.watchers = WatchRunner(db, settings)
    app.state.sync = SyncRunner(db, settings, app.state.knowledge, app.state.secret_box)
    app.state.telegram = TelegramService(db, settings, app.state.chat)
    app.state.voice = build_voice(settings)
    app.state.notify = NotifyService(db, settings, telegram=app.state.telegram)
    app.state.tasks.notifier = app.state.notify
    app.state.remote_approval = RemoteApprovalService(
        db, settings, app.state.chat.broker, notify=app.state.notify
    )
    app.state.chat.broker.listeners.append(app.state.remote_approval.on_pending)
    app.state.device_nudger = devices_svc.ApprovalNudger(db, app.state.notify)
    app.state.chat.broker.listeners.append(app.state.device_nudger.on_pending)
    app.state.watchers.notifier = app.state.notify
    app.state.meter.on_threshold = _budget_alert(app.state.notify)
    app.state.meter.on_recorded = _spend_alert(app.state.notify, settings)
    # Stored in the DB: limits survive restarts and are shared across API processes.
    app.state.login_limiter = DbRateLimiter(
        db, settings.login_max_attempts, settings.login_window_seconds
    )
    app.state.setup_token = _setup_token(settings, db)

    # Order: outermost first. No CORS middleware on purpose: same-origin only.
    # The Telegram webhook, Twilio's remote-approval callbacks and the Vero Helper carry no
    # cookies; they're checked by a secret header, Twilio's signature and the device key.
    app.add_middleware(
        CSRFMiddleware,
        allowed_origins=settings.allowed_origins,
        exempt={
            telegram.WEBHOOK_PATH,
            *remote_approval_svc.CALLBACK_PATHS,
            *devices.CSRF_EXEMPT,
        },
    )
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.cookie_secure)

    app.include_router(auth.router)
    app.include_router(account.router)
    app.include_router(admin.router)
    app.include_router(chats.router)
    app.include_router(presets.router)
    app.include_router(models_api.router)
    app.include_router(tools_api.router)
    app.include_router(knowledge.router)
    app.include_router(memory.router)
    app.include_router(graph.router)
    app.include_router(extensions.router)
    app.include_router(settings_api.router)
    app.include_router(shares.router)
    app.include_router(tasks.router)
    app.include_router(watchers.router)
    app.include_router(integrations.router)
    app.include_router(sync.router)
    app.include_router(telegram.router)
    app.include_router(artifacts.router)
    app.include_router(voice.router)
    app.include_router(notifications.router)
    app.include_router(remote_approval.router)
    app.include_router(devices.router)
    app.include_router(usage.router)
    app.include_router(security_api.router)
    app.include_router(chief.router)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


def _setup_token(settings: Settings, db: Database) -> str:
    """First-run code required to create the owner, so nobody else on the network can
    claim a fresh instance. Logged only while no user exists."""
    with db.session() as s:
        if (s.scalar(select(func.count()).select_from(User)) or 0) == 0:
            return issue_setup_token(settings)
    # Owner exists: setup is closed; keep an unguessable value anyway.
    if settings.setup_token:
        return settings.setup_token.get_secret_value()
    return secrets.token_urlsafe(18)
