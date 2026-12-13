"""A stand-in for the parts of the ElevenLabs API that Vero uses, for tests.

It follows the official SDK's requests and messages (elevenlabs-python 2.x) and checks
them strictly: the key header, the fields, the audio format. It cannot understand speech,
so every recording "says" TEXT; partial results grow a word per quarter second of audio.
Text to speech answers with real MP3 (made with ffmpeg when it is installed, else WAV).

    python -I tests/elevenlabs_standin.py 11440   # key: KEY below; 127.0.0.1 only

STANDIN_FAIL=realtime|stt|tts makes that service answer with an error (fallback tests).
STANDIN_DELAY_MS adds a fixed delay before each answer, like a real network.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import wave
from io import BytesIO
from typing import Any

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, Response

KEY = "sk_standin_" + "0" * 40
TEXT = "Hey Vero, what's on my plate today?"
RATE = 16_000
BYTES_PER_WORD = RATE * 2 // 4  # a word per quarter second of audio

app = FastAPI()
app.state.log = []  # what each request looked like, for tests to inspect


def _fail(what: str) -> bool:
    return os.environ.get("STANDIN_FAIL", "") == what


async def _delay() -> None:
    ms = int(os.environ.get("STANDIN_DELAY_MS", "0") or 0)
    if ms:
        await asyncio.sleep(ms / 1000)


def _unauthorized() -> JSONResponse:
    if _fail("permissions"):  # a real key without Text to Speech allowed
        detail = {
            "status": "missing_permissions",
            "message": "The API key you used is missing the permission text_to_speech to "
            "execute this operation.",
        }
        return JSONResponse({"detail": detail}, status_code=401)
    return JSONResponse({"detail": {"status": "invalid_api_key"}}, status_code=401)


@app.post("/v1/speech-to-text")
async def speech_to_text(request: Request) -> Response:
    if request.headers.get("xi-api-key") != KEY:
        return _unauthorized()
    form = await request.form()
    upload = form.get("file")
    model = form.get("model_id")
    terms = form.getlist("keyterms")
    app.state.log.append({"stt": {"model_id": model, "keyterms": terms}})
    if not model or upload is None or isinstance(upload, str):
        return JSONResponse({"detail": "model_id and file are required"}, status_code=422)
    if any(len(t) > 50 or len(str(t).split()) > 5 for t in terms) or len(terms) > 1000:
        return JSONResponse({"detail": "bad keyterms"}, status_code=422)
    await _delay()
    if _fail("stt"):
        return JSONResponse({"detail": "standin failure"}, status_code=500)
    data = await upload.read()
    if len(data) < 100:
        return JSONResponse({"detail": "audio too short"}, status_code=400)
    return JSONResponse({"language_code": "en", "text": TEXT, "words": []})


def _audio(text: str, fmt: str = "mp3_44100_128") -> bytes:
    """About a third of a second per word of a soft tone: raw PCM for pcm_16000, else MP3
    when ffmpeg is here (WAV when it isn't)."""
    seconds = max(0.4, 0.33 * len(text.split()))
    frames = int(RATE * seconds)
    raw = b"".join(
        struct.pack("<h", int(2000 * math.sin(2 * math.pi * 330 * i / RATE))) for i in range(frames)
    )
    if fmt == "pcm_16000":
        return raw
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        out = subprocess.run(  # noqa: S603 - fixed arguments, ffmpeg from PATH
            [ffmpeg, "-loglevel", "quiet", "-f", "s16le", "-ar", str(RATE), "-ac", "1",
             "-i", "pipe:0", "-f", "mp3", "-b:a", "64k", "pipe:1"],
            input=raw, capture_output=True, check=False,
        ).stdout  # fmt: skip
        if out:
            return out
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(raw)
    return buf.getvalue()


@app.post("/v1/text-to-speech/{voice_id}/stream")
async def text_to_speech(voice_id: str, request: Request) -> Response:
    if request.headers.get("xi-api-key") != KEY:
        return _unauthorized()
    body: dict[str, Any] = await request.json()
    app.state.log.append({"tts": {"voice_id": voice_id, **body, **request.query_params}})
    if voice_id == "missing":
        return JSONResponse({"detail": {"status": "voice_not_found"}}, status_code=404)
    if (
        not isinstance(body.get("text"), str)
        or not body["text"].strip()
        or not body.get("model_id")
    ):
        return JSONResponse({"detail": "text and model_id are required"}, status_code=422)
    await _delay()
    if _fail("tts"):
        return JSONResponse({"detail": "standin failure"}, status_code=500)
    fmt = request.query_params.get("output_format", "mp3_44100_128")
    return Response(_audio(body["text"], fmt), media_type="audio/mpeg")


@app.websocket("/v1/speech-to-text/realtime")
async def realtime(ws: WebSocket) -> None:
    q = ws.query_params
    app.state.log.append({"realtime": {k: q.getlist(k) for k in q}})
    if ws.headers.get("xi-api-key") != KEY:
        await ws.close(code=1008)  # the real service refuses the handshake
        return
    if q.get("audio_format") != "pcm_16000" or not q.get("model_id"):
        await ws.close(code=1008)
        return
    if len(q.getlist("keyterms")) > 50 or any(len(t) > 20 for t in q.getlist("keyterms")):
        await ws.close(code=1008)
        return
    await ws.accept()
    await _delay()
    if _fail("realtime"):
        await ws.send_text(json.dumps({"message_type": "quota_exceeded", "error": "standin"}))
        await ws.close()
        return
    await ws.send_text(
        json.dumps({"message_type": "session_started", "session_id": "standin", "config": {}})
    )
    received = 0
    words = TEXT.split()
    while True:
        msg = await ws.receive()
        if msg["type"] == "websocket.disconnect":
            return
        data = json.loads(msg.get("text") or "{}")
        if data.get("message_type") != "input_audio_chunk" or data.get("sample_rate") != RATE:
            await ws.send_text(json.dumps({"message_type": "input_error", "error": "bad chunk"}))
            continue
        audio = base64.b64decode(data.get("audio_base_64") or "")
        if len(audio) % 2:
            await ws.send_text(json.dumps({"message_type": "input_error", "error": "odd bytes"}))
            continue
        before = received // BYTES_PER_WORD
        received += len(audio)
        now = min(len(words), received // BYTES_PER_WORD)
        if now != before and now:
            await ws.send_text(
                json.dumps({"message_type": "partial_transcript", "text": " ".join(words[:now])})
            )
        if data.get("commit"):
            await _delay()
            if received < RATE // 4:  # under a quarter second
                kind = {"message_type": "insufficient_audio_activity", "error": "no speech"}
                await ws.send_text(json.dumps(kind))
            else:
                await ws.send_text(
                    json.dumps({"message_type": "committed_transcript", "text": TEXT})
                )
            received = 0


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
