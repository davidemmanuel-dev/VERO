"""Voice API: turn a recording into text, and text into speech.

The microphone is opened only by the web app, after the user presses the mic button. A
recording is checked (type, magic bytes, size, length), sent to the configured speech
service, and dropped: it is kept only when the user turned on "Keep voice recordings".
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import re
import time
import wave
from collections import defaultdict, deque
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from vero.api.deps import current_user, get_db
from vero.api.schemas import In, ObjId
from vero.models import Conversation, User, VoiceClip, VoiceWord
from vero.security.sessions import SESSION_COOKIE, user_for_token
from vero.services import voice_words as words
from vero.services.prefs import Prefs
from vero.voice import (
    LIVE_RATE,
    MAX_AUDIO_BYTES,
    AudioRejected,
    LiveSpeechToText,
    VoiceError,
    check_audio,
    speakable,
)

router = APIRouter(prefix="/api/voice", tags=["voice"])

# Per user, per window: enough for a conversation, not for running up the speech bill.
# Live transcripts send the recording so far every few seconds, hence the higher count.
LIMITS = {"transcribe": (300, 600.0), "speak": (600, 600.0), "live": (200, 600.0)}
_recent: dict[tuple[str, str], deque[float]] = defaultdict(deque)
_live_open: dict[str, int] = defaultdict(int)  # live sessions per user right now
MAX_LIVE_PER_USER = 2


def _not_private(request: Request, user_id: str, conversation_id: str | None) -> None:
    """Speech services may be in the cloud: a private chat never uses them."""
    if not conversation_id:
        return
    with request.app.state.db.session() as db:
        conv = db.get(Conversation, conversation_id)
        if conv is not None and conv.user_id == user_id and conv.private:
            raise HTTPException(400, "Server voice isn't available in a private chat.")


def _allowed(user_id: str, what: str) -> bool:
    count, window = LIMITS[what]
    q = _recent[(user_id, what)]
    now = time.monotonic()
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= count:
        return False
    q.append(now)
    return True


def _limit(user_id: str, what: str) -> None:
    if not _allowed(user_id, what):
        raise HTTPException(429, "Too many voice requests; wait a few minutes")


class VoiceStatus(BaseModel):
    stt: bool
    tts: str  # off | browser | server
    max_seconds: int
    keep_recordings: bool
    read_aloud: bool
    wake: bool = False  # a "Hey Vero" model is installed (and speech to text is on)
    live: bool = False  # words appear while you speak (WebSocket /api/voice/live)


WAKE_MAX_BYTES = 5 * 1024 * 1024


def wake_model(request: Request) -> bytes | None:
    """The operator's "Hey Vero" model, if it looks like one: an ONNX file (a protobuf that
    starts with its IR version) of at most 5 MB. Read fresh, so replacing it needs no restart."""
    path = request.app.state.settings.wake_model_path
    if path is None:
        return None
    try:
        if not path.is_file() or not 100 <= path.stat().st_size <= WAKE_MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    return data if data[:1] == b"\x08" else None


class TranscriptOut(BaseModel):
    text: str
    kept: bool


class SpeakIn(In):
    text: str = Field(min_length=1, max_length=4000)


@router.get("", response_model=VoiceStatus)
def status(
    request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> VoiceStatus:
    v = request.app.state.voice
    prefs = request.app.state.prefs
    return VoiceStatus(
        stt=v.stt is not None,
        tts=v.tts_mode,
        max_seconds=request.app.state.settings.voice_max_seconds,
        keep_recordings=bool(prefs.value(db, user, "voice.keep_recordings")),
        read_aloud=bool(prefs.value(db, user, "voice.read_aloud")),
        wake=v.stt is not None and wake_model(request) is not None,
        live=v.stt is not None and v.live is not None,
    )


@router.get("/wake-model")
def get_wake_model(request: Request, user: User = Depends(current_user)) -> Response:
    """The "Hey Vero" model for the browser's on-device detector. Signed-in users only."""
    data = wake_model(request) if request.app.state.voice.stt is not None else None
    if data is None:
        raise HTTPException(404, "No wake word model is installed")
    return Response(
        data,
        media_type="application/octet-stream",
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


async def _body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "Recording too long")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_AUDIO_BYTES:
            raise HTTPException(413, "Recording too long")
        chunks.append(chunk)
    return b"".join(chunks)


def spoken_language(prefs: Prefs, db: Session, user: User) -> str | None:
    """The language you speak (Settings > Voice), for the speech service. Telling it beats
    letting it guess: on a short clip, or with an accent, a guess can pick the wrong
    language and turn what you said into nonsense. "detect" lets it guess."""
    value = str(prefs.value(db, user, "voice.language") or "")
    return value if _LANG.fullmatch(value) else None


@router.post("/transcribe", response_model=TranscriptOut)
async def transcribe(
    request: Request,
    conversation_id: str | None = Query(default=None, pattern=r"^[a-f0-9]{32}$"),
    language: str | None = Query(default=None, pattern=r"^[a-z]{2}$"),
    # A live (interim) transcript of a recording still going on: never kept.
    partial: bool = False,
    user: User = Depends(current_user),
) -> TranscriptOut:
    v = request.app.state.voice
    if v.stt is None:
        raise HTTPException(404, "Speech to text is not set up on this server")
    _not_private(request, user.id, conversation_id)
    _limit(user.id, "transcribe")
    data = await _body(request)
    try:
        kind = check_audio(
            data,
            request.headers.get("content-type", ""),
            request.app.state.settings.voice_max_seconds,
        )
    except AudioRejected as exc:
        raise HTTPException(400, str(exc)) from None
    with request.app.state.db.session() as db:
        me = db.get(User, user.id)
        graph = bool(me and request.app.state.prefs.value(db, me, "voice.name_hints"))
        prompt = words.hints(db, user.id, graph=graph) or None
        mine = words.list_words(db, user.id)
        if me is not None and not language:
            language = spoken_language(request.app.state.prefs, db, me)
    try:
        text = await v.stt.transcribe(data, kind, language, prompt)
    except VoiceError as exc:
        raise HTTPException(502, str(exc)) from None
    text = words.fix(text, mine)
    kept = False
    with request.app.state.db.session() as db:
        if not partial and bool(request.app.state.prefs.value(db, user, "voice.keep_recordings")):
            conv = db.get(Conversation, conversation_id) if conversation_id else None
            db.add(
                VoiceClip(
                    user_id=user.id,
                    conversation_id=conv.id if conv and conv.user_id == user.id else None,
                    media_type=f"audio/{kind}",
                    data=data,
                    transcript=text,
                )
            )
            db.commit()
            kept = True
    return TranscriptOut(text=text, kept=kept)


@router.post("/speak")
async def speak(
    request: Request,
    body: SpeakIn,
    conversation_id: str | None = Query(default=None, pattern=r"^[a-f0-9]{32}$"),
    user: User = Depends(current_user),
) -> StreamingResponse:
    v = request.app.state.voice
    if v.tts is None:
        raise HTTPException(404, "Server speech is not set up; the app uses on-device voices")
    _not_private(request, user.id, conversation_id)
    _limit(user.id, "speak")
    text = speakable(body.text)
    if not text:
        raise HTTPException(400, "Nothing to say")
    stream = v.tts.speak(text).__aiter__()
    try:
        first = await stream.__anext__()  # errors become an HTTP error, not a cut-off stream
    except StopAsyncIteration:
        raise HTTPException(502, "The speech service sent no audio") from None
    except VoiceError as exc:
        raise HTTPException(502, str(exc)) from None

    async def rest() -> AsyncIterator[bytes]:
        yield first
        try:
            async for chunk in stream:
                yield chunk
        except VoiceError:
            return  # the client plays what arrived

    return StreamingResponse(
        rest(), media_type=v.tts.media_type, headers={"cache-control": "no-store"}
    )


# -- live: words while you speak -------------------------------------------------------------
# The browser streams 16 kHz 16-bit mono PCM as binary messages, then {"type": "commit"}
# when you stop (or {"type": "cancel"}). The server answers {"type": "ready"} once the speech
# service is connected, {"type": "partial", "text"} while you talk, then one {"type":
# "final", "text", "kept"} and closes; on trouble {"type": "error", "message"} and the app
# falls back to uploading the recording. One utterance per connection; the key stays here.
MAX_FRAME = 64_000  # ~2 s of audio in one message: the app sends ~100 ms at a time
COMMIT_WAIT = 10.0
_CONV = re.compile(r"[a-f0-9]{32}")
_LANG = re.compile(r"[a-z]{2}")


class _Refused(Exception):
    pass


def _wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(LIVE_RATE)
        w.writeframes(pcm)
    return out.getvalue()


@router.websocket("/live")
async def live(ws: WebSocket) -> None:
    app = ws.app
    settings = app.state.settings
    v = app.state.voice
    # A WebSocket has no CORS preflight and isn't covered by the CSRF check: only this
    # app's own pages may open one with the user's cookie.
    if (
        v.live is None
        or (ws.headers.get("origin") or "").rstrip("/") not in settings.allowed_origins
    ):
        await ws.close(code=1008)
        return
    cid = ws.query_params.get("conversation_id") or None
    lang = ws.query_params.get("language") or None
    if (cid and not _CONV.fullmatch(cid)) or (lang and not _LANG.fullmatch(lang)):
        await ws.close(code=1008)
        return
    with app.state.db.session() as db:
        user = user_for_token(db, ws.cookies.get(SESSION_COOKIE))
        if user is None:
            await ws.close(code=1008)
            return
        conv = db.get(Conversation, cid) if cid else None
        if conv is not None and (conv.user_id != user.id or conv.private):
            await ws.close(code=1008)  # a private chat never uses a cloud speech service
            return
        user_id = user.id
        prefs = app.state.prefs
        graph = bool(prefs.value(db, user, "voice.name_hints"))
        prompt = words.hints(db, user_id, graph=graph) or None
        mine = words.list_words(db, user_id)
        keep = bool(prefs.value(db, user, "voice.keep_recordings"))
        lang = lang or spoken_language(prefs, db, user)
        conv_id = conv.id if conv is not None else None
    if _live_open[user_id] >= MAX_LIVE_PER_USER or not _allowed(user_id, "live"):
        await ws.close(code=1013)  # try again later: the app uploads the recording instead
        return
    _live_open[user_id] += 1
    try:
        await ws.accept()
        try:
            text, pcm = await _relay(ws, v.live, lang, prompt, mine, settings.voice_max_seconds)
        except (VoiceError, _Refused) as exc:
            await _send(ws, {"type": "error", "message": str(exc)[:200]})
            await ws.close(code=1011)
            return
        if text is None:  # cancelled or gone
            await ws.close()
            return
        kept = False
        if keep and text and pcm:
            with app.state.db.session() as db:
                db.add(
                    VoiceClip(
                        user_id=user_id,
                        conversation_id=conv_id,
                        media_type="audio/wav",
                        data=_wav(pcm),
                        transcript=text,
                    )
                )
                db.commit()
                kept = True
        await _send(ws, {"type": "final", "text": text, "kept": kept})
        await ws.close()
    finally:
        _live_open[user_id] -= 1


async def _send(ws: WebSocket, msg: dict[str, object]) -> None:
    with contextlib.suppress(Exception):  # the browser went away
        await ws.send_text(json.dumps(msg))


async def _relay(
    ws: WebSocket,
    live_stt: LiveSpeechToText,
    lang: str | None,
    prompt: str | None,
    mine: list[VoiceWord],
    max_seconds: int,
) -> tuple[str | None, bytes]:
    """Browser <-> speech service for one utterance. (text, audio); text None: cancelled."""
    committed = asyncio.Event()
    pcm = bytearray()
    limit = max_seconds * LIVE_RATE * 2

    async with live_stt.session(lang, prompt) as stream_t:
        await _send(ws, {"type": "ready"})

        async def pump() -> bool:
            """Browser -> service. True: committed; False: cancelled or gone."""
            while True:
                msg = await ws.receive()
                if msg["type"] == "websocket.disconnect":
                    return False
                data = msg.get("bytes")
                if data is not None:
                    if len(data) > MAX_FRAME or len(data) % 2:
                        raise _Refused("That audio isn't in the expected format.")
                    if len(pcm) + len(data) > limit:
                        committed.set()
                        await stream_t.commit()  # the longest recording allowed
                        return True
                    pcm.extend(data)
                    await stream_t.send(data)
                    continue
                try:
                    kind = json.loads(msg.get("text") or "{}").get("type")
                except (ValueError, AttributeError):
                    kind = None
                if kind == "commit":
                    committed.set()
                    await stream_t.commit()
                    return True
                if kind == "cancel":
                    return False

        async def heard() -> str:
            """Service -> browser: partial text as it comes, then the final transcript."""
            done: list[str] = []
            async for ev in stream_t.events():
                if ev.kind == "partial":
                    shown = " ".join([*done, ev.text]).strip()
                    await _send(ws, {"type": "partial", "text": words.fix(shown, mine)})
                    continue
                if ev.text:
                    done.append(ev.text)
                if committed.is_set():
                    return words.fix(" ".join(done).strip(), mine)
            raise VoiceError("Speech service closed the connection")

        sender = asyncio.create_task(pump())
        receiver = asyncio.create_task(heard())
        try:
            await asyncio.wait(
                {sender, receiver},
                timeout=max_seconds + 30,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if receiver.done():
                return receiver.result(), bytes(pcm)  # raises the service's error
            if not sender.done():
                raise VoiceError("The recording went on too long")
            if not sender.result():
                return None, b""
            try:
                return await asyncio.wait_for(receiver, COMMIT_WAIT), bytes(pcm)
            except TimeoutError:
                raise VoiceError("Speech service took too long") from None
        finally:
            for t in (sender, receiver):
                t.cancel()
            await asyncio.gather(sender, receiver, return_exceptions=True)


# -- words it keeps getting wrong -----------------------------------------------------------
class WordIn(In):
    heard: str = Field(min_length=1, max_length=60)
    meant: str = Field(min_length=1, max_length=60)


class WordOut(BaseModel):
    id: str
    heard: str
    meant: str


@router.get("/words", response_model=list[WordOut])
def list_words(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[WordOut]:
    return [WordOut(id=w.id, heard=w.heard, meant=w.meant) for w in words.list_words(db, user.id)]


@router.post("/words", response_model=WordOut, status_code=201)
def add_word(
    body: WordIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> WordOut:
    try:
        w = words.add_word(db, user.id, body.heard, body.meant)
    except words.WordError as exc:
        raise HTTPException(400, str(exc)) from None
    db.commit()
    return WordOut(id=w.id, heard=w.heard, meant=w.meant)


@router.delete("/words/{wid}", status_code=204)
def delete_word(
    wid: ObjId, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> None:
    w = db.get(VoiceWord, wid)
    if w is None or w.user_id != user.id:
        raise HTTPException(404, "Not found")
    db.delete(w)
    db.commit()
