"""Voice: speech to text and text to speech behind a small provider interface.

Providers (chosen by the operator, see config.py):
  stt  openai  any OpenAI-compatible POST {url}/audio/transcriptions (OpenAI, Groq, or a
               local faster-whisper / Speaches server: nothing leaves the house)
       fake    tests only
       elevenlabs  ElevenLabs Scribe (POST /v1/speech-to-text); your names go as keyterms
  tts  openai  any POST {url}/audio/speech (OpenAI, Kokoro-FastAPI, Speaches/Piper)
       elevenlabs  ElevenLabs (POST /v1/text-to-speech/{voice_id}/stream), a voice you pick
       browser the web app speaks with on-device voices only (no server involved)
       fake    tests only

Audio is checked before it is sent anywhere: an allowed type, magic bytes that match, a size
and (for WAV) a length limit. It is held in memory only; it is kept afterwards only when the
user turned on "Keep voice recordings" (api/voice.py).
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import math
import re
import struct
import wave
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from typing import Literal, Protocol
from urllib.parse import quote, urlencode

import httpx
from pydantic import SecretStr
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from vero.config import Settings
from vero.security.redact import redact

log = logging.getLogger(__name__)

MAX_AUDIO_BYTES = 10_000_000
MAX_TTS_CHARS = 1_000
AUDIO_TYPES = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/x-m4a": "mp4",
    "audio/mpeg": "mp3",
}


class VoiceError(Exception):
    """Shown to the user; never contains a key or a provider's raw response."""


class AudioRejected(VoiceError):
    pass


def check_audio(data: bytes, media_type: str, max_seconds: int) -> str:
    """The audio's real format (by its bytes), or AudioRejected."""
    kind = AUDIO_TYPES.get(media_type.split(";")[0].strip().lower())
    if kind is None:
        raise AudioRejected("Unsupported audio type")
    if not data:
        raise AudioRejected("No audio")
    if len(data) > MAX_AUDIO_BYTES:
        raise AudioRejected("Recording too long")
    sniffed = (
        "wav" if data[:4] == b"RIFF" and data[8:12] == b"WAVE"
        else "webm" if data[:4] == b"\x1a\x45\xdf\xa3"
        else "ogg" if data[:4] == b"OggS"
        else "mp4" if data[4:8] == b"ftyp"
        else "mp3" if data[:3] == b"ID3" or (data[0] == 0xFF and data[1] & 0xE0 == 0xE0)
        else None
    )  # fmt: skip
    if sniffed != kind:
        raise AudioRejected("The file is not the audio it claims to be")
    if kind == "wav":
        try:
            with wave.open(io.BytesIO(data)) as w:
                seconds = w.getnframes() / max(1, w.getframerate())
        except (wave.Error, EOFError, struct.error):
            raise AudioRejected("Damaged WAV file") from None
        if seconds > max_seconds:
            raise AudioRejected(f"Recording too long (max {max_seconds} seconds)")
    return kind


def speakable(text: str) -> str:
    """Control characters out, length capped."""
    clean = "".join(c if c.isprintable() or c in "\n " else " " for c in text).strip()
    return clean[:MAX_TTS_CHARS]


class SpeechToText(Protocol):
    async def transcribe(
        self, audio: bytes, kind: str, language: str | None, prompt: str | None = None
    ) -> str: ...


@dataclass(frozen=True)
class LiveEvent:
    kind: Literal["partial", "final"]
    text: str


class LiveStream(Protocol):
    """One utterance, transcribed while it is spoken: PCM in, partial and final text out."""

    async def send(self, pcm: bytes) -> None: ...
    async def commit(self) -> None: ...
    def events(self) -> AsyncIterator[LiveEvent]: ...


class LiveSpeechToText(Protocol):
    def session(
        self, language: str | None, prompt: str | None
    ) -> AbstractAsyncContextManager[LiveStream]: ...


class TextToSpeech(Protocol):
    media_type: str

    def speak(self, text: str) -> AsyncIterator[bytes]: ...


@dataclass
class OpenAISTT:
    url: str
    model: str
    api_key: str | None
    transport: httpx.AsyncBaseTransport | None = None
    timeout: float = 60.0

    async def transcribe(
        self, audio: bytes, kind: str, language: str | None, prompt: str | None = None
    ) -> str:
        headers = {"authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        data = {"model": self.model, "response_format": "json"}
        if language:
            data["language"] = language
        if prompt:  # names to listen for (services/voice_words.py)
            data["prompt"] = prompt
        files = {"file": (f"speech.{kind}", audio, f"audio/{kind}")}
        try:
            async with httpx.AsyncClient(
                transport=self.transport, timeout=self.timeout, follow_redirects=False
            ) as c:
                r = await c.post(
                    f"{self.url.rstrip('/')}/audio/transcriptions",
                    headers=headers,
                    data=data,
                    files=files,
                )
        except httpx.HTTPError as exc:
            raise VoiceError(f"Speech service unreachable ({type(exc).__name__})") from None
        if r.status_code != 200:
            raise VoiceError(f"Speech service error ({r.status_code})")
        try:
            text = r.json().get("text", "")
        except ValueError:
            raise VoiceError("Speech service sent an unexpected answer") from None
        return str(text).strip()


@dataclass
class OpenAITTS:
    url: str
    model: str
    voice: str
    api_key: str | None
    transport: httpx.AsyncBaseTransport | None = None
    timeout: float = 60.0
    media_type: str = "audio/mpeg"

    async def speak(self, text: str) -> AsyncIterator[bytes]:
        headers = {"content-type": "application/json"}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        body = {"model": self.model, "voice": self.voice, "input": text, "response_format": "mp3"}
        try:
            async with (
                httpx.AsyncClient(
                    transport=self.transport, timeout=self.timeout, follow_redirects=False
                ) as c,
                c.stream(
                    "POST", f"{self.url.rstrip('/')}/audio/speech", headers=headers, json=body
                ) as r,
            ):
                if r.status_code != 200:
                    raise VoiceError(f"Speech service error ({r.status_code})")
                async for chunk in r.aiter_bytes():
                    yield chunk
        except httpx.HTTPError as exc:
            raise VoiceError(f"Speech service unreachable ({type(exc).__name__})") from None


# Keyterms (ElevenLabs): at most 1000, each up to 50 characters and 5 words, none of these
# characters. Kept to 100: above that ElevenLabs bills every request as at least 20 seconds.
KEYTERM_BAD = set("<>{}[]\\")
MAX_KEYTERMS = 100


def keyterms(prompt: str | None) -> list[str]:
    """The names hint ("Adaeze, Project Apollo, Lekki") as ElevenLabs keyterms."""
    out: list[str] = []
    for raw in (prompt or "").split(","):
        term = " ".join("".join(" " if c in KEYTERM_BAD else c for c in raw).split())
        if term and len(term) <= 50 and len(term.split()) <= 5 and term not in out:
            out.append(term)
        if len(out) >= MAX_KEYTERMS:
            break
    return out


# ElevenLabs says why it refused in {"detail": {"status": ..., "message": ...}}. Only the
# status (a short word) and a permission name are kept: never the free text.
_ELEVEN_WHY = {
    "invalid_api_key": "ElevenLabs doesn't know this key: copy it again, or make a new one",
    "missing_permissions": "the key isn't allowed to use {perm}: turn it on for the key in "
    "ElevenLabs > Developers > API keys",
    "detected_unusual_activity": "ElevenLabs blocked free-tier use from this connection "
    "(it does this behind VPNs and proxies): turn the VPN off, or use a paid plan",
    "quota_exceeded": "the ElevenLabs credit is used up",
    "voice_not_found": "the voice ID isn't in your ElevenLabs voices",
}
_PERMISSION = re.compile(r"permission[s]? ([a-z_]{3,40})")


def eleven_error(status_code: int, body: bytes) -> VoiceError:
    """A VoiceError naming ElevenLabs' reason, when it gives one we know."""
    status = perm = ""
    try:
        detail = json.loads(body or b"{}").get("detail")
        if isinstance(detail, dict):
            status = str(detail.get("status", ""))
            found = _PERMISSION.search(str(detail.get("message", "")))
            perm = found.group(1) if found else ""
    except (ValueError, AttributeError):
        pass
    why = _ELEVEN_WHY.get(status)
    if why is None:
        return VoiceError(f"Speech service error ({status_code})")
    return VoiceError(
        f"Speech service error ({status_code}: {status}) — "
        + why.format(perm=perm.replace("_", " ") or "this")
    )


@dataclass
class ElevenLabsSTT:
    url: str
    model: str
    api_key: str
    transport: httpx.AsyncBaseTransport | None = None
    timeout: float = 60.0

    async def transcribe(
        self, audio: bytes, kind: str, language: str | None, prompt: str | None = None
    ) -> str:
        data: dict[str, str | list[str]] = {"model_id": self.model, "tag_audio_events": "false"}
        if language:
            data["language_code"] = language
        terms = keyterms(prompt)
        if terms:  # names to listen for (services/voice_words.py); +20% on ElevenLabs' price
            data["keyterms"] = terms
        files = {"file": (f"speech.{kind}", audio, f"audio/{kind}")}
        try:
            async with httpx.AsyncClient(
                transport=self.transport, timeout=self.timeout, follow_redirects=False
            ) as c:
                r = await c.post(
                    f"{self.url.rstrip('/')}/v1/speech-to-text",
                    headers={"xi-api-key": self.api_key},
                    data=data,
                    files=files,
                )
        except httpx.HTTPError as exc:
            raise VoiceError(f"Speech service unreachable ({type(exc).__name__})") from None
        if r.status_code != 200:
            raise eleven_error(r.status_code, r.content)
        try:
            text = r.json().get("text", "")
        except (ValueError, AttributeError):
            raise VoiceError("Speech service sent an unexpected answer") from None
        return str(text).strip()


@dataclass
class ElevenLabsTTS:
    url: str
    model: str
    voice_id: str
    api_key: str
    transport: httpx.AsyncBaseTransport | None = None
    timeout: float = 60.0
    media_type: str = "audio/mpeg"
    output_format: str = "mp3_44100_128"  # vero voicecheck asks for pcm_16000

    async def speak(self, text: str) -> AsyncIterator[bytes]:
        voice = quote(self.voice_id, safe="")
        try:
            async with (
                httpx.AsyncClient(
                    transport=self.transport, timeout=self.timeout, follow_redirects=False
                ) as c,
                c.stream(
                    "POST",
                    f"{self.url.rstrip('/')}/v1/text-to-speech/{voice}/stream",
                    params={"output_format": self.output_format},
                    headers={"xi-api-key": self.api_key, "content-type": "application/json"},
                    json={"text": text, "model_id": self.model},
                ) as r,
            ):
                if r.status_code != 200:
                    raise eleven_error(r.status_code, await r.aread())
                async for chunk in r.aiter_bytes():
                    yield chunk
        except httpx.HTTPError as exc:
            raise VoiceError(f"Speech service unreachable ({type(exc).__name__})") from None


# -- live transcription (ElevenLabs Scribe realtime) -----------------------------------------
LIVE_RATE = 16_000  # PCM 16-bit mono, little endian
MAX_LIVE_KEYTERMS = 50  # realtime limits: 50 terms of at most 20 characters
_MESSAGE_TYPE = re.compile(r"[a-z_]{1,40}")


def live_keyterms(prompt: str | None) -> list[str]:
    return [t for t in keyterms(prompt) if len(t) <= 20][:MAX_LIVE_KEYTERMS]


def _ws_url(url: str) -> str:
    base = url.rstrip("/")
    if base.startswith("https://"):
        return "wss://" + base[len("https://") :]
    if base.startswith("http://"):
        return "ws://" + base[len("http://") :]
    return base


@dataclass
class _ElevenLabsStream:
    ws: ClientConnection

    async def send(self, pcm: bytes) -> None:
        await self._send(base64.b64encode(pcm).decode(), commit=False)

    async def commit(self) -> None:
        await self._send("", commit=True)

    async def _send(self, audio: str, *, commit: bool) -> None:
        msg = {
            "message_type": "input_audio_chunk",
            "audio_base_64": audio,
            "commit": commit,
            "sample_rate": LIVE_RATE,
        }
        try:
            await self.ws.send(json.dumps(msg))
        except ConnectionClosed:
            # The service may have said why before closing (quota, terms, ...).
            async for _ in self.events():
                pass
            raise VoiceError("Speech service closed the connection") from None

    async def events(self) -> AsyncIterator[LiveEvent]:
        try:
            async for raw in self.ws:
                try:
                    data = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if not isinstance(data, dict):
                    continue
                kind = str(data.get("message_type", ""))
                if kind == "partial_transcript":
                    yield LiveEvent("partial", str(data.get("text", "")))
                elif kind == "committed_transcript":
                    yield LiveEvent("final", str(data.get("text", "")).strip())
                elif kind == "insufficient_audio_activity":
                    yield LiveEvent("final", "")  # a commit with nothing said
                elif "error" in kind or "error" in data or kind in _LIVE_FAILURES:
                    # Only the type: the service's own message could echo what was said.
                    name = kind if _MESSAGE_TYPE.fullmatch(kind) else "error"
                    raise VoiceError(f"Speech service error ({name})")
        except ConnectionClosed:
            return


_LIVE_FAILURES = {
    "quota_exceeded",
    "rate_limited",
    "commit_throttled",
    "unaccepted_terms",
    "queue_overflow",
    "resource_exhausted",
    "session_time_limit_exceeded",
    "chunk_size_exceeded",
    "invalid_request",
}


@dataclass
class ElevenLabsLive:
    url: str
    model: str
    api_key: str
    open_timeout: float = 8.0
    # Tests: connect without the environment's proxy.
    proxy: str | Literal[True] | None = True

    @asynccontextmanager
    async def session(self, language: str | None, prompt: str | None) -> AsyncIterator[LiveStream]:
        params: list[tuple[str, str]] = [
            ("model_id", self.model),
            ("audio_format", "pcm_16000"),
            ("commit_strategy", "manual"),  # the app decides when you've finished
        ]
        if language:
            params.append(("language_code", language))
        params += [("keyterms", t) for t in live_keyterms(prompt)]
        url = f"{_ws_url(self.url)}/v1/speech-to-text/realtime?{urlencode(params)}"
        try:
            ws = await connect(
                url,
                additional_headers={"xi-api-key": self.api_key},
                open_timeout=self.open_timeout,
                max_size=1_000_000,
                user_agent_header="vero",
                proxy=self.proxy,
            )
        except InvalidStatus as exc:
            raise eleven_error(exc.response.status_code, bytes(exc.response.body or b"")) from None
        except (OSError, TimeoutError, InvalidHandshake) as exc:
            raise VoiceError(f"Speech service unreachable ({type(exc).__name__})") from None
        try:
            yield _ElevenLabsStream(ws)
        finally:
            await ws.close()


class FakeSTT:
    """Tests: a fixed sentence, so a test can tell what was "heard"."""

    TEXT = "Hello Vero, this is the test microphone."

    def __init__(self) -> None:
        self.calls: list[tuple[int, str]] = []
        self.prompts: list[str | None] = []
        self.languages: list[str | None] = []

    async def transcribe(
        self, audio: bytes, kind: str, language: str | None, prompt: str | None = None
    ) -> str:
        self.calls.append((len(audio), kind))
        self.prompts.append(prompt)
        self.languages.append(language)
        return self.TEXT


class FakeTTS:
    """Tests: a quiet tone, a quarter second per word, as WAV."""

    media_type = "audio/wav"

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def speak(self, text: str) -> AsyncIterator[bytes]:
        self.calls.append(text)
        rate = 16_000
        frames = int(rate * 0.25 * max(1, len(text.split())))
        out = io.BytesIO()
        with wave.open(out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(
                b"".join(
                    struct.pack("<h", int(1500 * math.sin(2 * math.pi * 440 * i / rate)))
                    for i in range(frames)
                )
            )
        data = out.getvalue()
        for i in range(0, len(data), 16_384):  # streamed in pieces, like a real service
            yield data[i : i + 16_384]


@dataclass
class _FakeStream:
    """Tests: a word of FakeSTT.TEXT per quarter second of audio, all of it on commit."""

    owner: FakeLive
    received: int = 0
    _queue: list[LiveEvent | None] = field(default_factory=list)
    _wake: asyncio.Event = field(default_factory=asyncio.Event)

    def _put(self, ev: LiveEvent | None) -> None:
        self._queue.append(ev)
        self._wake.set()

    async def send(self, pcm: bytes) -> None:
        before = self.received // 8_000
        self.received += len(pcm)
        words = FakeSTT.TEXT.split()
        if self.received // 8_000 != before:
            self._put(
                LiveEvent("partial", " ".join(words[: min(len(words), self.received // 8_000)]))
            )

    async def commit(self) -> None:
        self.owner.commits.append(self.received)
        self._put(LiveEvent("final", FakeSTT.TEXT if self.received >= 4_000 else ""))

    async def events(self) -> AsyncIterator[LiveEvent]:
        while True:
            await self._wake.wait()
            self._wake.clear()
            while self._queue:
                ev = self._queue.pop(0)
                if ev is None:
                    return
                yield ev


class FakeLive:
    def __init__(self) -> None:
        self.prompts: list[str | None] = []
        self.languages: list[str | None] = []
        self.commits: list[int] = []

    @asynccontextmanager
    async def session(self, language: str | None, prompt: str | None) -> AsyncIterator[LiveStream]:
        self.prompts.append(prompt)
        self.languages.append(language)
        stream = _FakeStream(self)
        try:
            yield stream
        finally:
            stream._put(None)


@dataclass
class Voice:
    stt: SpeechToText | None
    tts: TextToSpeech | None
    tts_mode: str  # off | browser | server
    live: LiveSpeechToText | None = None  # words while you speak (ElevenLabs only)


def _elevenlabs_key(settings: Settings, own: SecretStr | None) -> str | None:
    key = settings.elevenlabs_api_key or own
    return key.get_secret_value() if key else None


def build_voice(settings: Settings) -> Voice:
    stt: SpeechToText | None = None
    live: LiveSpeechToText | None = None
    if settings.voice_stt == "elevenlabs":
        el_key = _elevenlabs_key(settings, settings.voice_stt_api_key)
        if el_key:
            stt = ElevenLabsSTT(settings.elevenlabs_url, settings.elevenlabs_stt_model, el_key)
            if settings.elevenlabs_live:
                live = ElevenLabsLive(
                    settings.elevenlabs_url, settings.elevenlabs_live_model, el_key
                )
        else:
            log.warning("VERO_VOICE_STT=elevenlabs needs VERO_ELEVENLABS_API_KEY: voice input off")
    elif settings.voice_stt == "openai":
        key = settings.voice_stt_api_key
        secret = key.get_secret_value() if key else None
        stt = OpenAISTT(settings.voice_stt_url, settings.voice_stt_model, secret)
    elif settings.voice_stt == "fake" and settings.enable_fake_provider:
        stt = FakeSTT()
        live = FakeLive()
    tts: TextToSpeech | None = None
    mode = "browser" if settings.voice_tts == "browser" else "off"
    if settings.voice_tts == "openai":
        key = settings.voice_tts_api_key
        tts = OpenAITTS(
            settings.voice_tts_url,
            settings.voice_tts_model,
            settings.voice_tts_voice,
            key.get_secret_value() if key else None,
        )
        mode = "server"
    elif settings.voice_tts == "elevenlabs":
        tts_key = _elevenlabs_key(settings, settings.voice_tts_api_key)
        if tts_key:
            # Without VERO_ELEVENLABS_VOICE_ID, Vero's default ElevenLabs voice speaks.
            tts = ElevenLabsTTS(
                settings.elevenlabs_url,
                settings.elevenlabs_tts_model,
                settings.elevenlabs_voice,
                tts_key,
            )
            mode = "server"
        else:
            # Not a crash: replies are read with the device's own voices instead.
            log.warning(
                "VERO_VOICE_TTS=elevenlabs needs VERO_ELEVENLABS_API_KEY: using on-device voices"
            )
            mode = "browser"
    elif settings.voice_tts == "fake" and settings.enable_fake_provider:
        tts = FakeTTS()
        mode = "server"
    return Voice(stt, tts, mode, live)


def safe_error(exc: Exception) -> str:
    return redact(str(exc))[:200]
