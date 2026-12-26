"""Every Claude process stops once its reply is over.

They used to be left running: the task that was closing one was cancelled as soon as the
reply had been read. Each kept about 14 threads, so after a dozen or so replies the api
container reached its process limit and Vero stopped answering."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from tests.test_providers import FakeSDKClient, delta, result
from vero.providers.base import ChatRequest, TextDelta, TurnDone, TurnError
from vero.providers.claude import ClaudeProvider


class SlowToClose(FakeSDKClient):
    """Closing takes a moment, as the real CLI does, and a cancel interrupts it."""

    closed = False

    async def __aexit__(self, *exc: object) -> None:
        await asyncio.sleep(0.05)
        self.closed = True


class Hangs(SlowToClose):
    async def receive_response(self) -> AsyncIterator[Any]:
        yield delta("Hel")
        await asyncio.Event().wait()


def provider(tmp_path: Path, client: type[SlowToClose], messages: list[Any]) -> tuple[Any, list]:
    made: list[SlowToClose] = []

    def factory(options: Any) -> SlowToClose:
        made.append(client(options, messages))
        return made[-1]

    p = ClaudeProvider(["m"], tmp_path / "h", tmp_path / "c", None, client_factory=factory)
    return p, made


def ask() -> ChatRequest:
    return ChatRequest(model="m", system_prompt=None, history=[], user_message="hi")


async def read_until(p: Any, kind: type) -> None:
    """Read a reply the way ChatService does: stop at the event that ends it."""
    events = p.stream(ask())
    async for ev in events:
        if isinstance(ev, kind):
            break
    await events.aclose()


@pytest.mark.parametrize("failed", [False, True])
async def test_a_finished_reply_closes_its_process(tmp_path: Path, failed: bool) -> None:
    end = result(is_error=True, subtype="error_max_turns") if failed else result(result="Hey!")
    p, made = provider(tmp_path, SlowToClose, [end])
    await read_until(p, TurnError if failed else TurnDone)
    await asyncio.sleep(0.2)
    assert [c.closed for c in made] == [True]


async def test_a_stopped_reply_closes_its_process(tmp_path: Path) -> None:
    p, made = provider(tmp_path, Hangs, [])
    await read_until(p, TextDelta)
    assert [c.closed for c in made] == [True]
