"""Live transcription: words while you speak, over a WebSocket that only Vero's own pages
can open, with the speech service's key kept on the server.

The ElevenLabs code is run against tests/elevenlabs_standin.py, which follows the official
SDK's protocol and checks each request strictly."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from tests import elevenlabs_standin as standin
from tests.conftest import BASE
from tests.test_chat import new_chat
from vero.models import VoiceClip
from vero.security.sessions import SESSION_COOKIE
from vero.voice import (
    ElevenLabsLive,
    ElevenLabsSTT,
    ElevenLabsTTS,
    FakeLive,
    FakeSTT,
    FakeTTS,
    Voice,
    VoiceError,
    build_voice,
    live_keyterms,
)

SECOND = b"\x10\x00" * 16_000  # one second of 16 kHz 16-bit audio


def _hdr(c: TestClient, origin: str | None = BASE) -> dict[str, str]:
    """The browser's handshake: its origin and the session cookie (the test client keeps
    Secure cookies to https://, and a test WebSocket is ws://)."""
    out = {"cookie": f"{SESSION_COOKIE}={c.cookies.get(SESSION_COOKIE) or ''}"}
    if origin is not None:
        out["origin"] = origin
    return out


@pytest.fixture
def live(app: FastAPI) -> FakeLive:
    v = Voice(FakeSTT(), FakeTTS(), "server", FakeLive())
    app.state.voice = v
    assert isinstance(v.live, FakeLive)
    return v.live


def _messages(ws: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while True:
        try:
            msg = ws.receive_text()
        except WebSocketDisconnect:
            return out
        out.append(json.loads(msg))
        if out[-1]["type"] in ("final", "error"):
            return out


def _talk(
    owner: TestClient, frames: int = 10, path: str = "/api/voice/live"
) -> list[dict[str, Any]]:
    with owner.websocket_connect(path, headers=_hdr(owner)) as ws:
        assert json.loads(ws.receive_text()) == {"type": "ready"}
        for _ in range(frames):
            ws.send_bytes(SECOND[:3_200])  # 100 ms
        ws.send_text(json.dumps({"type": "commit"}))
        return _messages(ws)


def test_words_appear_while_talking_and_the_text_is_final_on_commit(
    owner: TestClient, live: FakeLive
) -> None:
    assert owner.get("/api/voice").json()["live"] is True
    msgs = _talk(owner, frames=10)  # one second
    partials = [m["text"] for m in msgs if m["type"] == "partial"]
    assert partials[0] == "Hello" and partials[-1] == "Hello Vero, this is"
    assert msgs[-1] == {"type": "final", "text": FakeSTT.TEXT, "kept": False}
    assert live.commits == [32_000]


def test_live_needs_this_site_and_a_session(
    client: TestClient, owner: TestClient, live: FakeLive
) -> None:
    # Another site's page can't use the user's cookie for a WebSocket.
    for origin in ("https://evil.example", None):
        with (
            pytest.raises(WebSocketDisconnect) as e,
            owner.websocket_connect("/api/voice/live", headers=_hdr(owner, origin)) as ws,
        ):
            ws.receive_text()
        assert e.value.code == 1008
    with (
        pytest.raises(WebSocketDisconnect) as e,
        owner.websocket_connect("/api/voice/live", headers={"origin": BASE}) as ws,
    ):
        ws.receive_text()
    assert e.value.code == 1008
    assert live.prompts == []  # the speech service was never reached


def test_not_in_a_private_chat_and_not_when_off(
    owner: TestClient, app: FastAPI, live: FakeLive
) -> None:
    from vero.models import Conversation

    cid = new_chat(owner)
    with app.state.db.session() as db:
        conv = db.get(Conversation, cid)
        assert conv is not None
        conv.private = True
        db.commit()
    with (
        pytest.raises(WebSocketDisconnect),
        owner.websocket_connect(
            f"/api/voice/live?conversation_id={cid}", headers=_hdr(owner)
        ) as ws,
    ):
        ws.receive_text()
    for bad in ("conversation_id=nope", "language=english"):
        with (
            pytest.raises(WebSocketDisconnect),
            owner.websocket_connect(f"/api/voice/live?{bad}", headers=_hdr(owner)) as ws,
        ):
            ws.receive_text()
    assert live.prompts == []
    app.state.voice = Voice(FakeSTT(), FakeTTS(), "server")  # no live service
    assert owner.get("/api/voice").json()["live"] is False
    with (
        pytest.raises(WebSocketDisconnect),
        owner.websocket_connect("/api/voice/live", headers=_hdr(owner)) as ws,
    ):
        ws.receive_text()


def test_odd_audio_is_refused_and_cancel_sends_nothing(owner: TestClient, live: FakeLive) -> None:
    with owner.websocket_connect("/api/voice/live", headers=_hdr(owner)) as ws:
        ws.receive_text()
        ws.send_bytes(b"\x00" * 3)  # not 16-bit samples
        msgs = _messages(ws)
    assert msgs[-1]["type"] == "error" and "format" in msgs[-1]["message"]
    with owner.websocket_connect("/api/voice/live", headers=_hdr(owner)) as ws:
        ws.receive_text()
        ws.send_bytes(SECOND[:3_200])
        ws.send_text(json.dumps({"type": "cancel"}))
        assert [m["type"] for m in _messages(ws)] in ([], ["partial"])
    assert live.commits == []


def test_recordings_are_kept_only_when_asked_and_names_are_fixed(
    owner: TestClient, app: FastAPI, live: FakeLive
) -> None:
    r = owner.post("/api/voice/words", json={"heard": "test microphone", "meant": "Tolu's mic"})
    assert r.status_code == 201
    owner.put("/api/settings/voice.keep_recordings", json={"value": True})
    msgs = _talk(owner, frames=5)
    assert msgs[-1]["kept"] is True and msgs[-1]["text"].endswith("Tolu's mic.")
    assert live.prompts[-1] == "Tolu's mic"  # the names to listen for
    with app.state.db.session() as db:
        clip = db.scalars(select(VoiceClip)).one()
        assert clip.media_type == "audio/wav" and clip.data[:4] == b"RIFF"
        assert len(clip.data) == 44 + 16_000  # half a second


def test_too_many_at_once_is_refused(owner: TestClient, live: FakeLive, monkeypatch: Any) -> None:
    from vero.api import voice as api

    monkeypatch.setitem(api._live_open, next(iter(api._live_open), "x"), 0)
    me = owner.get("/api/auth/me").json()["id"]
    monkeypatch.setitem(api._live_open, me, api.MAX_LIVE_PER_USER)
    with (
        pytest.raises(WebSocketDisconnect) as e,
        owner.websocket_connect("/api/voice/live", headers=_hdr(owner)) as ws,
    ):
        ws.receive_text()
    assert e.value.code == 1013


# -- the real ElevenLabs code, against the stand-in ---------------------------------------------
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def standin_url() -> Iterator[str]:
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(standin.app, host="127.0.0.1", port=port, log_level="warning")
    )
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "stand-in didn't start"
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(5)


@pytest.fixture
def standin_env(monkeypatch: Any) -> Any:
    standin.app.state.log.clear()
    return monkeypatch


async def _live_once(stt: ElevenLabsLive, seconds: float, prompt: str | None = None) -> list[Any]:
    got: list[Any] = []
    async with stt.session("en", prompt) as s:
        chunk = SECOND[:3_200]
        for _ in range(int(seconds * 10)):
            await s.send(chunk)
        await s.commit()
        async for ev in s.events():
            got.append(ev)
            if ev.kind == "final":
                break
    return got


async def test_elevenlabs_live_speaks_the_sdk_protocol(standin_url: str, standin_env: Any) -> None:
    stt = ElevenLabsLive(standin_url, "scribe_v2_realtime", standin.KEY, proxy=None)
    names = "Adaeze, Project Apollo, A very long name of a place nobody says"
    got = await _live_once(stt, 1.0, names)
    assert [e.kind for e in got][-1] == "final" and got[-1].text == standin.TEXT
    assert [e.text for e in got if e.kind == "partial"][:2] == ["Hey", "Hey Vero,"]
    query = standin.app.state.log[-1]["realtime"]
    assert query["model_id"] == ["scribe_v2_realtime"] and query["audio_format"] == ["pcm_16000"]
    assert query["commit_strategy"] == ["manual"] and query["language_code"] == ["en"]
    assert query["keyterms"] == ["Adaeze", "Project Apollo"]  # realtime: 20 characters at most
    assert live_keyterms(",".join(f"name{i}" for i in range(80))) == [f"name{i}" for i in range(50)]
    # Nothing said: an empty final, not an error.
    got = await _live_once(stt, 0.1)
    assert got[-1].kind == "final" and got[-1].text == ""


async def test_elevenlabs_live_errors_never_show_the_key(
    standin_url: str, standin_env: Any
) -> None:
    bad = ElevenLabsLive(standin_url, "scribe_v2_realtime", "sk_" + "x" * 40, proxy=None)
    with pytest.raises(VoiceError) as e:
        await _live_once(bad, 0.5)
    assert "sk_" not in str(e.value)
    standin_env.setenv("STANDIN_FAIL", "realtime")
    stt = ElevenLabsLive(standin_url, "scribe_v2_realtime", standin.KEY, proxy=None)
    with pytest.raises(VoiceError) as e:
        await _live_once(stt, 0.5)
    assert str(e.value) == "Speech service error (quota_exceeded)"
    down = ElevenLabsLive("http://127.0.0.1:9", "m", standin.KEY, proxy=None, open_timeout=2)
    with pytest.raises(VoiceError, match="unreachable"):
        await _live_once(down, 0.1)


async def test_elevenlabs_batch_and_speech_against_the_standin(
    standin_url: str, standin_env: Any
) -> None:
    stt = ElevenLabsSTT(standin_url, "scribe_v2", standin.KEY)
    wav = b"RIFF" + b"\x00" * 2_000
    assert await stt.transcribe(wav, "wav", None, "Adaeze, Lekki") == standin.TEXT
    assert standin.app.state.log[-1]["stt"] == {
        "model_id": "scribe_v2",
        "keyterms": ["Adaeze", "Lekki"],
    }
    tts = ElevenLabsTTS(standin_url, "eleven_flash_v2_5", "voice123", standin.KEY)
    audio = b"".join([c async for c in tts.speak("Yo Jordan, how you doing?")])
    assert audio[:3] == b"ID3" or audio[:2] in (b"\xff\xfb", b"\xff\xf3") or audio[:4] == b"RIFF"
    assert standin.app.state.log[-1]["tts"]["output_format"] == "mp3_44100_128"
    missing = ElevenLabsTTS(standin_url, "eleven_flash_v2_5", "missing", standin.KEY)
    with pytest.raises(VoiceError, match=r"\(404: voice_not_found\)"):
        _ = [c async for c in missing.speak("hi")]


def test_the_live_endpoint_with_elevenlabs_end_to_end(
    standin_url: str, standin_env: Any, settings: Any, tmp_path: Any
) -> None:
    """The whole path: browser messages -> Vero -> (stand-in) ElevenLabs -> browser."""
    from tests.conftest import OWNER, SETUP_TOKEN, with_csrf
    from vero.main import create_app

    s = settings.model_copy(
        update={
            "voice_stt": "elevenlabs",
            "voice_tts": "elevenlabs",
            "elevenlabs_url": standin_url,
            "elevenlabs_voice_id": "voice123",
            "elevenlabs_api_key": __import__("pydantic").SecretStr(standin.KEY),
        }
    )
    app = create_app(s)
    v = build_voice(s)
    assert isinstance(v.live, ElevenLabsLive)
    v.live.proxy = None
    app.state.voice = v
    with TestClient(app, base_url=BASE) as c:
        with_csrf(c)
        c.post("/api/auth/setup", json={**OWNER, "setup_token": SETUP_TOKEN})
        with_csrf(c)
        status = c.get("/api/voice").json()
        assert status["live"] is True and status["tts"] == "server"
        t0 = time.monotonic()
        msgs = _talk(c, frames=12)
        assert msgs[-1] == {"type": "final", "text": standin.TEXT, "kept": False}
        assert time.monotonic() - t0 < 2.0
        assert any(m["type"] == "partial" for m in msgs)
        r = c.post("/api/voice/speak", json={"text": "Yo Jordan, how you doing?"})
        assert r.status_code == 200 and len(r.content) > 500
        # The service failing mid-call: an error the app can fall back from, never the key.
        standin_env.setenv("STANDIN_FAIL", "realtime")
        msgs = _talk(c, frames=3)
        assert msgs[-1]["type"] == "error" and "quota_exceeded" in msgs[-1]["message"]
        assert standin.KEY not in json.dumps(msgs)


def test_settings_turn_live_off(settings: Any) -> None:
    from pydantic import SecretStr

    on = settings.model_copy(
        update={"voice_stt": "elevenlabs", "elevenlabs_api_key": SecretStr(standin.KEY)}
    )
    assert isinstance(build_voice(on).live, ElevenLabsLive)
    off = on.model_copy(update={"elevenlabs_live": False})
    assert build_voice(off).live is None and build_voice(off).stt is not None


def test_voicecheck_reports_each_part_without_secrets(
    standin_url: str, standin_env: Any, tmp_path: Any, capsys: Any
) -> None:
    from vero import voicecheck

    for k, v in {
        "VERO_DATA_DIR": str(tmp_path / "vc"),
        "VERO_ENABLE_FAKE_PROVIDER": "true",
        "VERO_DEFAULT_MODEL": "fake:echo",
        "VERO_VOICE_STT": "elevenlabs",
        "VERO_VOICE_TTS": "elevenlabs",
        "VERO_ELEVENLABS_URL": standin_url,
        "VERO_ELEVENLABS_VOICE_ID": "voice123",
        "VERO_ELEVENLABS_API_KEY": standin.KEY,
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
    }.items():
        standin_env.setenv(k, v)
    assert voicecheck.run() == 0
    out = capsys.readouterr().out
    for part in ("Vero's voice", "Hearing you (upload)", "Live words", "Vero's answer"):
        assert f"[PASS] {part}" in out, out
    assert standin.KEY not in out and "voice123" not in out
    assert "Next reply in a call" not in out  # timed for Claude only
    # A wrong voice ID: a clear failure and a hint, still no key.
    standin_env.setenv("VERO_ELEVENLABS_VOICE_ID", "missing")
    assert voicecheck.run() == 1
    out = capsys.readouterr().out
    assert "[FAIL] Vero's voice" in out and "voice ID" in out and standin.KEY not in out
    # A key pasted with quotes and a space: a 401, and what is wrong with it, never the key.
    standin_env.setenv("VERO_ELEVENLABS_VOICE_ID", "voice123")
    pasted = " '" + "not-a-real" + "'"
    standin_env.setenv("VERO_ELEVENLABS_API_KEY", pasted)
    assert voicecheck.run() == 1
    out = capsys.readouterr().out
    assert "[FAIL] Vero's voice" in out and "quotes around it" in out, out
    assert "spaces or a line break" in out and "sk_" in out and "not-a-real" not in out


def test_elevenlabs_says_why_it_refused_a_key() -> None:
    import httpx

    from vero.voice import ElevenLabsSTT, ElevenLabsTTS, VoiceError, eleven_error

    def refuse(status: str, message: str = "") -> httpx.MockTransport:
        detail = {"status": status, "message": message}
        return httpx.MockTransport(lambda _: httpx.Response(401, json={"detail": detail}))

    async def speak(transport: httpx.MockTransport) -> str:
        tts = ElevenLabsTTS("https://x", "m", "v", "k", transport=transport)
        try:
            async for _ in tts.speak("hi"):
                pass
        except VoiceError as exc:
            return str(exc)
        return ""

    perm = refuse(
        "missing_permissions",
        "The API key you used is missing the permission text_to_speech to execute this.",
    )
    said = asyncio.run(speak(perm))
    assert "401: missing_permissions" in said and "text to speech" in said
    said = asyncio.run(speak(refuse("detected_unusual_activity", "Free Tier usage disabled")))
    assert "VPN" in said and "Free Tier" not in said  # ElevenLabs' own words aren't passed on

    stt = ElevenLabsSTT("https://x", "m", "k", transport=refuse("invalid_api_key"))
    with pytest.raises(VoiceError, match="doesn't know this key"):
        asyncio.run(stt.transcribe(b"x", "wav", None))
    # Anything else: only the status code, nothing the service wrote.
    odd = str(eleven_error(401, b'{"detail": {"status": "<script>", "message": "sk_123"}}'))
    assert odd == "Speech service error (401)"
    assert str(eleven_error(500, b"not json")) == "Speech service error (500)"


def test_voicecheck_times_a_calls_next_reply_in_a_started_claude(
    tmp_path: Any, monkeypatch: Any
) -> None:
    from tests.test_providers import FakeSDKClient, delta, result
    from vero import voicecheck
    from vero.config import Settings
    from vero.providers.claude import ClaudeProvider

    made: list[FakeSDKClient] = []

    def factory(options: Any) -> FakeSDKClient:
        c = FakeSDKClient(options, [delta("Doing well, Jordan."), result(result="Doing well.")])
        made.append(c)
        return c

    provider = ClaudeProvider(["claude-opus-5-5"], tmp_path / "h", tmp_path / "w", None, factory)

    class Registry:
        def resolve(self, model_id: str) -> tuple[Any, str]:
            return provider, model_id.split(":", 1)[1]

    monkeypatch.setattr(voicecheck, "build_registry", lambda _settings: Registry())
    monkeypatch.setattr(voicecheck, "CALL_PAUSE", 0.05)
    out: list[voicecheck.Check] = []
    settings = Settings(data_dir=tmp_path / "data")
    asyncio.run(voicecheck._call(settings, "claude:claude-opus-5-5", "Jordan", out))
    assert len(out) == 1 and out[0].ok, out
    assert out[0].name == "Next reply in a call"
    assert "Claude was already running" in out[0].detail
    # Two Claude processes: the first reply's, and the one started for the next turn,
    # which resumed the session and got the second message.
    assert len(made) == 2
    assert made[1].options.resume == "sess-123" and "after that" in made[1].prompts[0]
