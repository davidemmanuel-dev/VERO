"""Replies that survive the connection: a reply runs as a background job, not inside the
HTTP request that asked for it.

Every event of the reply is numbered and kept until a few minutes after it ends, so a
browser that lost its connection (a phone that locked, a page that reloaded, a train
tunnel) can ask for the events after the last one it saw and carry on where it was. Losing
the connection no longer stops the reply; only an explicit Stop does.

Only the person who asked can follow or stop a reply. Events are kept in memory only
(they are already in the database once the reply is saved), and a finished job is
dropped after KEEP_SECONDS.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("vero.replies")

KEEP_SECONDS = 300.0  # a finished reply can still be replayed for this long
HEARTBEAT_SECONDS = 15.0  # an idle stream sends a comment so proxies keep it open
STOP_WAIT_SECONDS = 10.0  # how long Stop waits for the partial reply to be saved
MAX_EVENTS = 50_000  # a runaway reply is cut off rather than filling memory

Event = dict[str, Any]


@dataclass(eq=False)
class ReplyJob:
    user_id: str
    conversation_id: str
    events: list[Event] = field(default_factory=list)
    done: bool = False
    finished_at: float | None = None
    task: asyncio.Task[None] | None = field(default=None, repr=False)
    changed: asyncio.Event = field(default_factory=asyncio.Event, repr=False)

    def _push(self, ev: Event) -> None:
        self.events.append(ev)
        self._wake()

    def _wake(self) -> None:
        # Wake everyone waiting, then re-arm for the next change.
        self.changed.set()
        self.changed = asyncio.Event()


class ReplyHub:
    def __init__(self) -> None:
        self._jobs: dict[str, ReplyJob] = {}

    # -- starting and finding --------------------------------------------------------
    def start(self, user_id: str, conversation_id: str, events: AsyncIterator[Event]) -> ReplyJob:
        """Run a reply's event stream in the background. The chat service already
        refuses a second reply in the same chat, so at most one job runs per chat."""
        self._sweep()
        job = ReplyJob(user_id, conversation_id)
        self._jobs[conversation_id] = job
        job.task = asyncio.create_task(self._drain(job, events), name=f"reply:{conversation_id}")
        return job

    def get(self, user_id: str, conversation_id: str) -> ReplyJob | None:
        """The reply for this chat, running or recently finished, if it is this person's."""
        self._sweep()
        job = self._jobs.get(conversation_id)
        if job is None or job.user_id != user_id:
            return None
        return job

    def running(self, user_id: str, conversation_id: str) -> bool:
        job = self.get(user_id, conversation_id)
        return job is not None and not job.done

    # -- following -------------------------------------------------------------------
    async def follow(
        self, job: ReplyJob, after: int = 0, heartbeat: float = HEARTBEAT_SECONDS
    ) -> AsyncIterator[tuple[int, Event] | None]:
        """Events numbered after `after` (1-based), then each new one as it comes, until
        the reply ends. Yields None when nothing happened for `heartbeat` seconds."""
        i = max(0, after)
        while True:
            if i < len(job.events):
                batch = job.events[i:]
                for ev in batch:
                    i += 1
                    yield i, ev
                continue
            if job.done:
                return
            waiter = job.changed
            # Let the background drain task publish an immediately available
            # first event before treating the stream as idle.
            await asyncio.sleep(0)
            if i < len(job.events) or job.done:
                continue
            try:
                await asyncio.wait_for(waiter.wait(), timeout=heartbeat)
            except TimeoutError:
                if i < len(job.events) or job.done:
                    continue
                yield None

    # -- stopping --------------------------------------------------------------------
    async def stop(self, user_id: str, conversation_id: str) -> bool:
        """Stop a running reply; the part written so far is saved as "stopped".
        False if there was nothing to stop."""
        job = self.get(user_id, conversation_id)
        if job is None or job.done or job.task is None:
            return False
        job.task.cancel()
        with contextlib.suppress(asyncio.CancelledError, TimeoutError):
            await asyncio.wait_for(asyncio.shield(job.task), timeout=STOP_WAIT_SECONDS)
        return True

    async def shutdown(self) -> None:
        """Server stopping: stop every reply (each saves what it has)."""
        tasks = [j.task for j in self._jobs.values() if j.task is not None and not j.done]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    # -- internals -------------------------------------------------------------------
    async def _drain(self, job: ReplyJob, events: AsyncIterator[Event]) -> None:
        try:
            async for ev in events:
                if len(job.events) >= MAX_EVENTS:
                    log.warning("reply in %s is too long; stopping it", job.conversation_id)
                    job._push({"event": "error", "data": {"message": "The reply was too long."}})
                    break
                job._push(ev)
        except asyncio.CancelledError:
            # Stopped on purpose (Stop, or the server shutting down). The chat service
            # has saved the partial reply; tell anyone following.
            job._push({"event": "stopped", "data": {}})
            raise
        except Exception:
            log.exception("reply in %s failed", job.conversation_id)
            job._push({"event": "error", "data": {"message": "The reply failed."}})
        finally:
            aclose = getattr(events, "aclose", None)
            if aclose is not None:
                with contextlib.suppress(Exception):
                    await aclose()
            job.done = True
            job.finished_at = time.monotonic()
            job._wake()

    def _sweep(self) -> None:
        now = time.monotonic()
        for cid, job in list(self._jobs.items()):
            if job.done and job.finished_at is not None and now - job.finished_at > KEEP_SECONDS:
                del self._jobs[cid]
