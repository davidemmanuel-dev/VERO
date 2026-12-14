"""`vero voicecheck`: try the real voice services with this server's own settings and keys,
and print what worked and how fast. Run it where Vero runs:

    docker compose exec api vero voicecheck

It makes Vero say a sentence (text to speech), listens to that audio the two ways the app
does (live while "speaking", and as one upload), and asks the chat model for a spoken-style
answer. Keys and voice IDs are never printed. It costs a few cents of service credit.
"""

from __future__ import annotations

import asyncio
import io
import re
import time
import wave
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass, replace
from typing import Any, cast

from vero.config import Settings
from vero.providers.base import ChatRequest, ProviderEvent, TextDelta, TurnDone, TurnError
from vero.providers.claude import DEFAULT_SYSTEM_PROMPT, ClaudeProvider
from vero.providers.registry import build_registry
from vero.security.redact import redact
from vero.services.spoken import spoken_block
from vero.voice import LIVE_RATE, ElevenLabsTTS, VoiceError, build_voice

PHRASE = "Hey Vero, what's on my plate today?"
FIRST_WORDS = "Hey Vero, how you doing? What should I focus on today?"
CALL_PAUSE = 3.0  # seconds between two turns of a call: Claude starts meanwhile
CHUNK = LIVE_RATE * 2 // 10  # 100 ms of 16-bit audio


@dataclass
class Check:
    name: str
    ok: bool | None  # None: skipped
    detail: str


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z']+", text.lower())


def _similar(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(set(wa) & set(wb)) / len(set(wa))


def _wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(LIVE_RATE)
        w.writeframes(pcm)
    return out.getvalue()


def _ms(seconds: float) -> str:
    return f"{seconds * 1000:.0f} ms"


async def _speech(settings: Settings, out: list[Check]) -> bytes | None:
    voice = build_voice(settings)
    if voice.tts is None:
        mode = voice.tts_mode
        out.append(Check("Vero's voice", None, f"server voice is off ({mode}): the device speaks"))
        return None
    t0 = time.monotonic()
    first = 0.0
    size = 0
    try:
        async for chunk in voice.tts.speak("Yo, it's Vero. How you doing?"):
            first = first or time.monotonic() - t0
            size += len(chunk)
    except VoiceError as exc:
        text = _explain(str(exc))
        if "401" in text or "LocalProtocolError" in text:
            text += _key_shape(settings)
        out.append(Check("Vero's voice", False, text))
        return None
    total = time.monotonic() - t0
    ok = size > 1000
    out.append(
        Check("Vero's voice", ok, f"first audio {_ms(first)}, all {_ms(total)} ({size} bytes)")
    )
    if not isinstance(voice.tts, ElevenLabsTTS):
        return None
    # The phrase as raw 16 kHz PCM: what a microphone would give the speech recogniser.
    pcm_tts = replace(voice.tts, output_format="pcm_16000", media_type="audio/pcm")
    try:
        pcm = b"".join([c async for c in pcm_tts.speak(PHRASE)])
    except VoiceError:
        return None
    return pcm[: len(pcm) - len(pcm) % 2]


async def _listening(settings: Settings, pcm: bytes | None, out: list[Check]) -> None:
    voice = build_voice(settings)
    if voice.stt is None:
        out.append(Check("Hearing you", None, "speech to text is off (VERO_VOICE_STT)"))
        return
    if pcm is None:
        out.append(
            Check("Hearing you", None, "needs the ElevenLabs voice to make a test recording")
        )
        return
    t0 = time.monotonic()
    try:
        text = await voice.stt.transcribe(_wav(pcm), "wav", None, None)
        took = time.monotonic() - t0
        ok = _similar(PHRASE, text) >= 0.6
        out.append(Check("Hearing you (upload)", ok, f'"{text}" in {_ms(took)}'))
    except VoiceError as exc:
        out.append(Check("Hearing you (upload)", False, _explain(str(exc))))
    if voice.live is None:
        out.append(Check("Live words", None, "off (VERO_ELEVENLABS_LIVE=false or not ElevenLabs)"))
        return
    try:
        async with voice.live.session(None, None) as s:
            partials = 0

            async def talk() -> None:
                for i in range(0, len(pcm), CHUNK):
                    await s.send(pcm[i : i + CHUNK])
                    await asyncio.sleep(0.1)  # at the pace of speech

            async def hear() -> str:
                nonlocal partials
                async for ev in s.events():
                    if ev.kind == "partial":
                        partials += 1
                    elif committed.is_set():
                        return ev.text
                return ""

            committed = asyncio.Event()
            listener = asyncio.create_task(hear())
            await talk()
            stopped = time.monotonic()
            committed.set()
            await s.commit()
            text = await asyncio.wait_for(listener, 15)
            took = time.monotonic() - stopped
        ok = _similar(PHRASE, text) >= 0.6
        out.append(
            Check(
                "Live words",
                ok,
                f'"{text}" ready {_ms(took)} after you stop ({partials} updates while talking)',
            )
        )
    except (VoiceError, TimeoutError) as exc:
        why = str(exc) or "no answer in time"
        out.append(Check("Live words", False, _explain(why)))


@dataclass
class _Turn:
    first: float = 0.0
    total: float = 0.0
    text: str = ""
    failed: str = ""
    session_id: str | None = None


async def _turn(provider: Any, req: ChatRequest) -> _Turn:
    t = _Turn()
    t0 = time.monotonic()
    try:
        # Read to the end, past TurnDone: stopping early cancels the provider while its
        # CLI process is still closing ("Event loop is closed" at exit).
        async with aclosing(
            cast(AsyncGenerator[ProviderEvent, None], provider.stream(req))
        ) as events:
            async for ev in events:
                if isinstance(ev, TextDelta):
                    t.first = t.first or time.monotonic() - t0
                    t.text += ev.text
                elif isinstance(ev, TurnError) and not t.failed:
                    t.failed = redact(ev.message)[:200]
                elif isinstance(ev, TurnDone):
                    t.total = time.monotonic() - t0
                    t.session_id = ev.session_id
    except Exception as exc:
        t.failed = t.failed or redact(str(exc))[:200]
    t.total = t.total or time.monotonic() - t0
    return t


def _request(local: str, name: str, words: str) -> ChatRequest:
    return ChatRequest(
        model=local,
        system_prompt=DEFAULT_SYSTEM_PROMPT,
        history=[],
        user_message=spoken_block(name) + words,
        max_turns=1,
        thinking={"type": "disabled"},
        effort="low",
    )


async def _reply(settings: Settings, model_id: str, name: str, out: list[Check]) -> None:
    registry = build_registry(settings)
    try:
        provider, local = registry.resolve(model_id)
    except Exception:
        out.append(Check("Vero's answer", False, f"unknown model {model_id}"))
        return
    t = await _turn(provider, _request(local, name, FIRST_WORDS))
    if t.failed:
        out.append(Check("Vero's answer", False, t.failed))
        return
    text = t.text
    sentences = len(re.findall(r"[.!?](\s|$)", text.strip())) or 1
    plain = not re.search(r"(^|\n)\s*([-*#>]|\d+\.)\s|\*\*|`|\[.+\]\(", text)
    ok = bool(text.strip()) and plain and sentences <= 4
    out.append(
        Check(
            "Vero's answer",
            ok,
            f"{model_id}: first words {_ms(t.first)}, done {_ms(t.total)}\n      “{text.strip()}”",
        )
    )


async def _call(settings: Settings, model_id: str, name: str, out: list[Check]) -> None:
    """Two spoken turns, as in a call: after the first, Vero starts Claude for the next
    one while you answer, so the second skips Claude's start-up. Claude only."""
    registry = build_registry(settings)
    try:
        provider, local = registry.resolve(model_id)
    except Exception:
        return
    if not isinstance(provider, ClaudeProvider):
        return
    first = await _turn(provider, replace(_request(local, name, FIRST_WORDS), prewarm=True))
    if first.failed or not first.session_id:
        return
    await asyncio.sleep(CALL_PAUSE)  # you, answering
    ready = bool(provider._spares)
    nxt = _request(local, name, "Cool. And after that, anything else?")
    second = await _turn(provider, replace(nxt, resume_session_id=first.session_id))
    if second.failed:
        out.append(Check("Next reply in a call", False, second.failed))
        return
    how = "Claude was already running" if ready and not provider._spares else "Claude started fresh"
    out.append(
        Check(
            "Next reply in a call",
            bool(second.text.strip()),
            f"{model_id}: first words {_ms(second.first)} ({how}; the call's first reply "
            f"{_ms(first.first)})",
        )
    )


async def _startup(settings: Settings, model_id: str, out: list[Check]) -> None:
    """How long Claude takes to get ready before any model work: Vero starts the Claude
    CLI for each reply. Only starts and stops it: no message, no cost."""
    registry = build_registry(settings)
    try:
        provider, local = registry.resolve(model_id)
    except Exception:
        return
    if not isinstance(provider, ClaudeProvider):
        return
    times = []
    try:
        for _ in range(2):  # the second is what a running server sees
            opts = provider.build_options(
                model=local,
                system_prompt=DEFAULT_SYSTEM_PROMPT,
                max_turns=1,
                max_budget_usd=None,
                resume=None,
                partial=True,
            )
            t0 = time.monotonic()
            async with provider.client_for(opts):
                times.append(time.monotonic() - t0)
    except Exception as exc:
        out.append(Check("Claude start-up", False, redact(str(exc))[:200]))
        return
    out.append(
        Check(
            "Claude start-up",
            True,
            f"{_ms(times[-1])} per reply before the model starts (first {_ms(times[0])})",
        )
    )


def _key_shape(settings: Settings) -> str:
    """What is wrong with how the key is written, without showing it: the mistakes that
    turn a good key into a 401."""
    key = settings.elevenlabs_api_key
    raw = key.get_secret_value() if key else ""
    if not raw:
        return ". VERO_ELEVENLABS_API_KEY is empty in this container"
    notes = []
    if raw != raw.strip():
        notes.append("spaces or a line break around it: remove them")
    bare = raw.strip()
    if bare[:1] in "\"'" or bare[-1:] in "\"'":
        notes.append("quotes around it: remove them")
    if not bare.strip("\"'").startswith("sk_"):
        notes.append("doesn't start with sk_ like an ElevenLabs key")
    if not notes:
        return f". The key this container has looks right ({len(raw)} characters)"
    return f". The key this container has ({len(raw)} characters): " + "; ".join(notes)


def _explain(error: str) -> str:
    """The error, with what to do about it: ElevenLabs' own reason when it gave one."""
    if " — " in error:
        return error
    return f"{error} — {_hint(error)}"


def _hint(error: str) -> str:
    if "LocalProtocolError" in error:
        return "the key is written wrongly"
    if "401" in error or "auth" in error:
        return "the API key is wrong or lacks Speech to Text / Text to Speech access"
    if "404" in error:
        return "the voice ID isn't in your ElevenLabs voices"
    if "quota" in error or "402" in error:
        return "the ElevenLabs credit or plan limit is used up"
    if "unreachable" in error:
        return "the server can't reach ElevenLabs (network or firewall)"
    return "see the message"


def _models_to_try(settings: Settings, model: str | None) -> list[str]:
    """The one asked for; else one of each Claude family (fast, middle, strongest), so the
    timings show which answers soonest on this machine; when the default is a Claude
    model; else the default model."""
    if model:
        return [model]
    if not settings.default_model.startswith("claude:"):
        return [settings.default_model]
    claude = [m for m in build_registry(settings).models() if m.provider == "claude"]
    picks: list[str] = []
    for family in ("haiku", "sonnet", "opus"):
        found = next((m.id for m in claude if family in m.model.lower()), None)
        if found:
            picks.append(found)
    return picks or [settings.default_model]


def run(model: str | None = None, name: str = "Jordan") -> int:
    settings = Settings()
    out: list[Check] = []

    async def go() -> None:
        pcm = await _speech(settings, out)
        await _listening(settings, pcm, out)
        await _startup(settings, model or settings.default_model, out)
        for model_id in _models_to_try(settings, model):
            await _reply(settings, model_id, name, out)
        await _call(settings, model or settings.default_model, name, out)

    asyncio.run(go())
    print("Vero voice check\n")
    for c in out:
        mark = "SKIP" if c.ok is None else ("PASS" if c.ok else "FAIL")
        print(f"  [{mark}] {c.name}: {redact(c.detail)}")
    answers = [c for c in out if c.name == "Vero's answer" and c.ok]
    if len(answers) > 1:
        print(
            "\n  Spoken replies use Settings > Voice > Model for spoken replies (empty: the chat's"
            "\n  own). Most of each wait above is Claude start-up, the same for every model."
        )
    failed = [c for c in out if c.ok is False]
    print("\nAll good: talk to Vero." if not failed else f"\n{len(failed)} problem(s) above.")
    return 1 if failed else 0
