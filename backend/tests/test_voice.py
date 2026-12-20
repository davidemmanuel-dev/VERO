"""Voice: a mocked provider turns recordings into text and text into speech; recordings are
checked, never kept unless asked for, and keys never leak; real providers are called the
OpenAI-compatible way."""

from __future__ import annotations

import io
import json
import wave
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from tests.conftest import login, make_user
from tests.test_knowledge import new_chat
from vero.config import DEFAULT_ELEVENLABS_VOICE_ID
from vero.models import VoiceClip
from vero.security.redact import redact
from vero.voice import (
    ElevenLabsSTT,
    ElevenLabsTTS,
    FakeSTT,
    FakeTTS,
    OpenAISTT,
    OpenAITTS,
    Voice,
    VoiceError,
    build_voice,
)


def _wav(seconds: float = 0.5, rate: int = 16_000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * seconds))
    return out.getvalue()


@pytest.fixture
def voice(app: FastAPI) -> Voice:
    v = Voice(FakeSTT(), FakeTTS(), "server")
    app.state.voice = v
    return v


def _say(c: TestClient, data: bytes, ctype: str = "audio/wav", **params: str) -> Any:
    return c.post(
        "/api/voice/transcribe", content=data, headers={"content-type": ctype}, params=params
    )


# -- transcript ---------------------------------------------------------------------------------
def test_recording_becomes_text_and_is_not_kept(
    app: FastAPI, owner: TestClient, voice: Voice
) -> None:
    status = owner.get("/api/voice").json()
    assert (
        status["stt"] is True and status["tts"] == "server" and status["keep_recordings"] is False
    )
    cid = new_chat(owner)
    r = _say(owner, _wav(), conversation_id=cid)
    assert r.status_code == 200, r.text
    assert r.json() == {"text": FakeSTT.TEXT, "kept": False}
    assert voice.stt.calls[-1][1] == "wav"  # type: ignore[union-attr]
    with app.state.db.session() as db:
        assert db.scalars(select(VoiceClip)).all() == []
    # Nothing written to the data folder either.
    assert not [p for p in app.state.settings.data_dir.rglob("*") if p.suffix in (".wav", ".webm")]


def test_recordings_are_kept_only_when_the_user_asks(
    app: FastAPI, owner: TestClient, voice: Voice
) -> None:
    owner.put("/api/settings/voice.keep_recordings", json={"value": True})
    cid = new_chat(owner)
    audio = _wav()
    r = _say(owner, audio, conversation_id=cid)
    assert r.json()["kept"] is True
    # Live (partial) transcripts of the same recording are never kept.
    assert _say(owner, audio, conversation_id=cid, partial="true").json()["kept"] is False
    with app.state.db.session() as db:
        clip = db.scalars(select(VoiceClip)).one()
        assert (
            clip.data == audio and clip.conversation_id == cid and clip.transcript == FakeSTT.TEXT
        )
    # Deleted with the chat.
    owner.delete(f"/api/chats/{cid}")
    with app.state.db.session() as db:
        assert db.scalars(select(VoiceClip)).all() == []


def test_bad_recordings_are_refused(owner: TestClient, voice: Voice, app: FastAPI) -> None:
    cases = [
        (b"MZ\x90\x00" + b"\x00" * 100, "audio/wav"),  # a program
        (b"<html><script>alert(1)</script>", "audio/webm"),
        (_wav(), "audio/webm"),  # a WAV that says it's WebM
        (_wav(), "text/plain"),
        (b"", "audio/wav"),
        (_wav()[:30], "audio/wav"),  # damaged
        (_wav(seconds=130, rate=8000), "audio/wav"),  # longer than 120 s
    ]
    for data, ctype in cases:
        r = _say(owner, data, ctype)
        assert r.status_code == 400, (ctype, r.text)
    big = b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 10_000_100
    assert _say(owner, big).status_code == 413
    assert voice.stt.calls == []  # type: ignore[union-attr]  # nothing reached the provider


def test_voice_needs_a_session_and_csrf(client: TestClient, app: FastAPI, voice: Voice) -> None:
    assert client.get("/api/voice").status_code == 401
    assert _say(client, _wav()).status_code in (401, 403)
    make_user(app, "eve")
    eve = login(app, "eve")
    raw = TestClient(app)
    raw.cookies.update(eve.cookies)
    r = raw.post("/api/voice/transcribe", content=_wav(), headers={"content-type": "audio/wav"})
    assert r.status_code == 403  # no CSRF token: refused before any audio is read


def test_off_unless_configured(app: FastAPI, owner: TestClient) -> None:
    settings = app.state.settings
    app.state.voice = build_voice(settings)
    status = owner.get("/api/voice").json()
    assert status["stt"] is False and status["tts"] == "browser"
    assert _say(owner, _wav()).status_code == 404
    assert owner.post("/api/voice/speak", json={"text": "hi"}).status_code == 404
    # The test providers can't be switched on without the test switch.
    fake = settings.model_copy(
        update={"voice_stt": "fake", "voice_tts": "fake", "enable_fake_provider": False}
    )
    v = build_voice(fake)
    assert v.stt is None and v.tts is None and v.tts_mode == "off"


# -- speech ----------------------------------------------------------------------------------
def test_speech_streams_audio(owner: TestClient, voice: Voice) -> None:
    r = owner.post("/api/voice/speak", json={"text": "First sentence. \x07Second one."})
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert r.content[:4] == b"RIFF" and len(r.content) > 16_384  # several streamed pieces
    assert voice.tts.calls == ["First sentence.  Second one."]  # type: ignore[union-attr]
    assert owner.post("/api/voice/speak", json={"text": "x" * 4001}).status_code == 422
    assert owner.post("/api/voice/speak", json={"text": "\x00\x01"}).status_code == 400


def test_a_failing_speech_service_is_an_error_not_a_silent_stream(
    owner: TestClient, app: FastAPI
) -> None:
    class Broken(FakeTTS):
        async def speak(self, text: str):  # type: ignore[no-untyped-def,override]
            raise VoiceError("Speech service error (500)")
            yield b""

    app.state.voice = Voice(None, Broken(), "server")
    r = owner.post("/api/voice/speak", json={"text": "hello"})
    assert r.status_code == 502 and "500" in r.json()["detail"]


# -- the real providers, against a mock server --------------------------------------------------
async def test_openai_compatible_requests_and_no_key_in_errors() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": " hi there "})
        if json.loads(req.content)["input"] == "fail":
            return httpx.Response(401, text="bad key sk-secret-123")
        return httpx.Response(200, content=b"ID3mp3data")

    t = httpx.MockTransport(handler)
    stt = OpenAISTT("http://stt.local/v1/", "whisper-1", "sk-secret-123", transport=t)
    assert await stt.transcribe(b"RIFF", "wav", "en") == "hi there"
    req = seen[-1]
    assert str(req.url) == "http://stt.local/v1/audio/transcriptions"
    assert req.headers["authorization"] == "Bearer sk-secret-123"
    body = req.content
    assert b'name="model"' in body and b"whisper-1" in body and b'filename="speech.wav"' in body
    assert b'name="language"' in body

    tts = OpenAITTS("http://tts.local/v1", "kokoro", "af_bella", None, transport=t)
    audio = b"".join([c async for c in tts.speak("hello")])
    assert audio == b"ID3mp3data" and "authorization" not in seen[-1].headers
    assert json.loads(seen[-1].content) == {
        "model": "kokoro",
        "voice": "af_bella",
        "input": "hello",
        "response_format": "mp3",
    }
    with pytest.raises(VoiceError) as err:
        _ = [c async for c in tts.speak("fail")]
    assert "sk-secret" not in str(err.value) and "401" in str(err.value)

    def down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused to http://user:sk-secret-123@x")

    stt_down = OpenAISTT(
        "http://stt.local/v1", "m", "sk-secret-123", transport=httpx.MockTransport(down)
    )
    with pytest.raises(VoiceError) as err:
        await stt_down.transcribe(b"RIFF", "wav", None)
    assert "sk-secret" not in str(err.value)


EL_KEY = "sk_" + "0f" * 24  # the shape of an ElevenLabs key (fake)


async def test_elevenlabs_requests_and_no_key_in_errors() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path == "/v1/speech-to-text":
            return httpx.Response(200, json={"language_code": "eng", "text": " Hey Vero "})
        if json.loads(req.content)["text"] == "fail":
            return httpx.Response(401, text=f"invalid api key {EL_KEY}")
        return httpx.Response(200, content=b"ID3mp3data")

    t = httpx.MockTransport(handler)
    stt = ElevenLabsSTT("https://el.local/", "scribe_v2", EL_KEY, transport=t)
    hint = "Adaeze, Project Apollo, Lekki, {bad}, " + "x" * 60 + ", one two three four five six"
    assert await stt.transcribe(b"RIFF", "wav", "en", hint) == "Hey Vero"
    req = seen[-1]
    assert str(req.url) == "https://el.local/v1/speech-to-text"
    assert req.headers["xi-api-key"] == EL_KEY and "authorization" not in req.headers
    body = req.content
    assert b'name="model_id"' in body and b"scribe_v2" in body
    assert b'name="file"; filename="speech.wav"' in body
    assert b'name="language_code"' in body
    # Each name is its own keyterm; unusable ones (too long, too many words) are left out.
    assert body.count(b'name="keyterms"') == 4
    for term in (b"Adaeze", b"Project Apollo", b"Lekki", b"\r\n\r\nbad\r\n"):
        assert term in body
    assert b"x" * 60 not in body and b"six" not in body
    # No names: no keyterms (they cost extra).
    await stt.transcribe(b"RIFF", "wav", None, None)
    assert b"keyterms" not in seen[-1].content and b"language_code" not in seen[-1].content

    tts = ElevenLabsTTS("https://el.local", "eleven_flash_v2_5", "voice/../x", EL_KEY, transport=t)
    audio = b"".join([c async for c in tts.speak("hello")])
    req = seen[-1]
    assert audio == b"ID3mp3data" and tts.media_type == "audio/mpeg"
    # The voice ID can't change the path.
    assert req.url.raw_path.split(b"?")[0] == b"/v1/text-to-speech/voice%2F..%2Fx/stream"
    assert req.url.params["output_format"] == "mp3_44100_128"
    assert json.loads(req.content) == {"text": "hello", "model_id": "eleven_flash_v2_5"}
    with pytest.raises(VoiceError) as err:
        _ = [c async for c in tts.speak("fail")]
    assert EL_KEY not in str(err.value) and "401" in str(err.value)
    assert redact(f"key={EL_KEY}").count(EL_KEY) == 0 and redact(EL_KEY) == "[REDACTED]"


def test_elevenlabs_settings(app: FastAPI) -> None:
    base = app.state.settings
    secret = SecretStr(EL_KEY)
    v = build_voice(
        base.model_copy(
            update={
                "voice_stt": "elevenlabs",
                "voice_tts": "elevenlabs",
                "elevenlabs_api_key": secret,
                "elevenlabs_voice_id": "JBFqnCBsd6RMkjVDRZzb",
            }
        )
    )
    assert isinstance(v.stt, ElevenLabsSTT) and v.stt.model == "scribe_v2"
    assert isinstance(v.tts, ElevenLabsTTS) and v.tts_mode == "server"
    assert v.tts.model == "eleven_flash_v2_5" and v.tts.url == "https://api.elevenlabs.io"
    # The key may also come from the voice settings' own key.
    v = build_voice(
        base.model_copy(update={"voice_stt": "elevenlabs", "voice_stt_api_key": secret})
    )
    assert isinstance(v.stt, ElevenLabsSTT) and v.stt.api_key == EL_KEY
    # Missing pieces don't stop Vero from starting: voice input off, on-device voices instead.
    v = build_voice(base.model_copy(update={"voice_stt": "elevenlabs", "voice_tts": "elevenlabs"}))
    assert v.stt is None and v.tts is None and v.tts_mode == "browser"
    v = build_voice(
        base.model_copy(update={"voice_tts": "elevenlabs", "elevenlabs_api_key": secret})
    )
    # No voice ID: Vero's default ElevenLabs voice, not the device's robotic one.
    assert isinstance(v.tts, ElevenLabsTTS) and v.tts_mode == "server"
    assert v.tts.voice_id == DEFAULT_ELEVENLABS_VOICE_ID
    v = build_voice(
        base.model_copy(
            update={
                "voice_tts": "elevenlabs",
                "elevenlabs_api_key": secret,
                "elevenlabs_voice_id": "  ",
            }
        )
    )
    assert isinstance(v.tts, ElevenLabsTTS) and v.tts.voice_id == DEFAULT_ELEVENLABS_VOICE_ID


def test_the_language_you_speak_goes_to_the_speech_service(owner: TestClient, voice: Voice) -> None:
    stt = voice.stt
    assert isinstance(stt, FakeSTT)
    _say(owner, _wav())
    assert stt.languages[-1] == "en"  # the default: never a guess on a two-second clip
    _say(owner, _wav(), language="fr")
    assert stt.languages[-1] == "fr"  # the app's own choice wins
    assert owner.put("/api/settings/voice.language", json={"value": "yo"}).status_code == 200
    _say(owner, _wav())
    assert stt.languages[-1] == "yo"
    owner.put("/api/settings/voice.language", json={"value": "detect"})
    _say(owner, _wav())
    assert stt.languages[-1] is None  # the service guesses
    assert owner.put("/api/settings/voice.language", json={"value": "xx"}).status_code == 400


# -- your own words ---------------------------------------------------------------------------
def test_names_are_hinted_and_corrections_applied(
    app: FastAPI, owner: TestClient, voice: Voice
) -> None:
    from vero.models import GraphEntity, User

    with app.state.db.session() as db:
        uid = db.scalar(select(User.id).where(User.username == "owner"))
        for name, kind, status in (("Adaeze", "person", "active"), ("Apollo", "project", "active"),
                                   ("Secret plan", "person", "pending"),
                                   ("Ship it", "goal", "active")):  # fmt: skip
            db.add(GraphEntity(user_id=uid, name=name, kind=kind, status=status, source="user"))
        db.commit()
    for bad in ({"heard": "x\x07y", "meant": "y"}, {"heard": "<b>", "meant": "y"},
                {"heard": "same", "meant": "Same"}):  # fmt: skip
        assert owner.post("/api/voice/words", json=bad).status_code in (400, 422), bad
    r = owner.post("/api/voice/words", json={"heard": "test microphone", "meant": "Tolu's mic"})
    assert r.status_code == 201
    wid = r.json()["id"]

    r = _say(owner, _wav())
    assert r.json()["text"] == "Hello Vero, this is the Tolu's mic."
    prompt = voice.stt.prompts[-1]  # type: ignore[union-attr]
    assert prompt is not None
    assert prompt.startswith("Tolu's mic") and "Adaeze" in prompt and "Apollo" in prompt
    assert "Secret plan" not in prompt and "Ship it" not in prompt  # unreviewed; not a name

    owner.put("/api/settings/voice.name_hints", json={"value": False})
    _say(owner, _wav())
    assert voice.stt.prompts[-1] == "Tolu's mic"  # type: ignore[union-attr]

    make_user(app, "bea", "correct horse battery staple bea")
    bea = login(app, "bea", "correct horse battery staple bea")
    assert bea.get("/api/voice/words").json() == []
    assert bea.delete(f"/api/voice/words/{wid}").status_code == 404
    assert _say(bea, _wav()).json()["text"] == FakeSTT.TEXT
    assert voice.stt.prompts[-1] is None  # type: ignore[union-attr]
    assert owner.delete(f"/api/voice/words/{wid}").status_code == 204


async def test_the_prompt_reaches_the_speech_service() -> None:
    seen: list[bytes] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.content)
        return httpx.Response(200, json={"text": "ok"})

    stt = OpenAISTT("https://stt.example/v1", "whisper-1", "k", httpx.MockTransport(handler))
    assert await stt.transcribe(b"RIFF", "wav", "en", "Adaeze, Apollo") == "ok"
    assert b'name="prompt"' in seen[-1] and b"Adaeze, Apollo" in seen[-1]


# -- "Hey Vero" -----------------------------------------------------------------------------------
FIXTURES = __import__("pathlib").Path(__file__).parents[2] / "frontend" / "e2e" / "fixtures"


def test_the_wake_model_is_served_only_when_installed(
    app: FastAPI, owner: TestClient, voice: Voice, tmp_path: Any
) -> None:
    settings = app.state.settings
    path = tmp_path / "hey_vero.onnx"
    app.state.settings = settings.model_copy(update={"voice_wake_model": path})
    assert owner.get("/api/voice").json()["wake"] is False
    assert owner.get("/api/voice/wake-model").status_code == 404

    path.write_bytes((FIXTURES / "wake-never.onnx").read_bytes())
    assert owner.get("/api/voice").json()["wake"] is True
    r = owner.get("/api/voice/wake-model")
    assert r.status_code == 200 and r.content == path.read_bytes()
    assert r.headers["content-type"] == "application/octet-stream"
    assert "private" in r.headers["cache-control"]
    assert TestClient(app).get("/api/voice/wake-model").status_code == 401  # signed in only

    # Not an ONNX file, or too big: treated as not installed.
    path.write_bytes(b"<html>" + b"x" * 500)
    assert owner.get("/api/voice/wake-model").status_code == 404
    path.write_bytes(b"\x08" + b"x" * (5 * 1024 * 1024))
    assert owner.get("/api/voice").json()["wake"] is False
    # No speech to text: no wake word either (the call couldn't hear you).
    path.write_bytes((FIXTURES / "wake-never.onnx").read_bytes())
    app.state.voice = build_voice(settings)
    assert owner.get("/api/voice").json()["wake"] is False
    assert owner.get("/api/voice/wake-model").status_code == 404


def test_a_wake_model_ships_and_yours_wins(
    app: FastAPI, owner: TestClient, voice: Voice, tmp_path: Any, monkeypatch: Any
) -> None:
    from vero import config

    shipped = tmp_path / "shipped.onnx"
    shipped.write_bytes((FIXTURES / "wake-never.onnx").read_bytes())
    monkeypatch.setattr(config, "BUNDLED_WAKE_MODEL", shipped)
    settings = app.state.settings
    assert settings.voice_wake_model is None
    # Nothing of yours in the data folder: the model that ships with Vero.
    assert settings.wake_model_path == shipped
    assert owner.get("/api/voice").json()["wake"] is True
    assert owner.get("/api/voice/wake-model").content == shipped.read_bytes()
    # Yours, in the data folder, is used instead.
    mine = settings.data_dir / "hey_vero.onnx"
    mine.write_bytes((FIXTURES / "wake-always.onnx").read_bytes())
    assert owner.get("/api/voice/wake-model").content == mine.read_bytes()
    # VERO_VOICE_WAKE=false: no Hey Vero at all.
    app.state.settings = settings.model_copy(update={"voice_wake": False})
    assert owner.get("/api/voice").json()["wake"] is False
    assert owner.get("/api/voice/wake-model").status_code == 404


def test_the_shipped_wake_model_is_the_one_its_notice_describes() -> None:
    import hashlib

    from vero.api.voice import WAKE_MAX_BYTES
    from vero.config import BUNDLED_WAKE_MODEL

    data = BUNDLED_WAKE_MODEL.read_bytes()
    assert 100 <= len(data) <= WAKE_MAX_BYTES  # what the server agrees to send
    notice = (BUNDLED_WAKE_MODEL.parent / "NOTICE.txt").read_text()
    assert f"sha256 {hashlib.sha256(data).hexdigest()}" in notice
    # Calibrated: the app's fixed 0.5 is the operating point the NOTICE reports.
    assert b"wake_shift" in data and "calibrate --threshold 0.7" in notice
