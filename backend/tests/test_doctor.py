"""`vero doctor`: each area's checks and fixes, settings Vero can't start with, the live
probes (through a stand-in network), the report and exit code, and that keys never show."""

from __future__ import annotations

import io
import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from vero import cli, doctor
from vero.config import OpenAICompatEndpoint, Settings
from vero.doctor import Finding
from vero.services import backup

CLAUDE_KEY = "sk-ant-api03-" + "x" * 40
EL_KEY = "sk_" + "a" * 48
BACKUP_KEY = "a long backup passphrase"


@pytest.fixture
def base(tmp_path: Path) -> Settings:
    """A plain, sensible setup: Claude with a key, nothing optional turned on."""
    return Settings(
        data_dir=tmp_path / "data",
        anthropic_api_key=SecretStr(CLAUDE_KEY),
        default_model="claude:claude-opus-5-5",
    )


def _with(settings: Settings, **update: object) -> Settings:
    return settings.model_copy(update=update)


def _make_db(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True)
    with closing(sqlite3.connect(settings.data_dir / "vero.db")) as con:
        con.execute("CREATE TABLE t (x)")


def _one(findings: list[Finding], name: str) -> Finding:
    found = [f for f in findings if f.name == name]
    assert len(found) == 1, findings
    return found[0]


# -- keys --------------------------------------------------------------------------------


def test_claude_key_ok(base: Settings) -> None:
    f = _one(doctor.check_keys(base, {}), "Claude API key")
    assert f.status == "ok" and CLAUDE_KEY not in f.detail


def test_missing_claude_key_fails_when_claude_is_default(base: Settings) -> None:
    f = _one(doctor.check_keys(_with(base, anthropic_api_key=None), {}), "Claude API key")
    assert f.status == "fail"
    assert "ANTHROPIC_API_KEY" in f.fix and "console.anthropic.com" in f.fix


def test_missing_claude_key_only_warns_with_another_default(base: Settings) -> None:
    ep = OpenAICompatEndpoint(name="ollama", base_url="http://ollama:11434/v1", models=["llama"])
    s = _with(base, anthropic_api_key=None, openai_compat=[ep], default_model="ollama:llama")
    findings = doctor.check_keys(s, {})
    assert _one(findings, "Claude API key").status == "warn"
    assert _one(findings, "Default model").status == "ok"
    assert _one(findings, "Model endpoint 'ollama'").status == "ok"


@pytest.mark.parametrize(
    ("raw", "words"),
    [
        (f" {CLAUDE_KEY}\n", "spaces or a line break"),
        (f'"{CLAUDE_KEY}"', "quotes"),
        ("sk-proj-" + "y" * 40, "doesn't start with sk-ant-"),
    ],
)
def test_badly_written_claude_key(base: Settings, raw: str, words: str) -> None:
    f = _one(doctor.check_keys(_with(base, anthropic_api_key=SecretStr(raw)), {}), "Claude API key")
    assert f.status == "fail" and words in f.detail
    assert raw.strip().strip('"') not in f.detail and f"{len(raw)} characters" in f.detail


def test_unknown_default_model(base: Settings) -> None:
    f = _one(doctor.check_keys(_with(base, default_model="gpt:4o"), {}), "Default model")
    assert f.status == "fail" and "'gpt'" in f.detail and "claude" in f.detail


def test_default_model_not_in_list_warns(base: Settings) -> None:
    f = _one(doctor.check_keys(_with(base, default_model="claude:nope"), {}), "Default model")
    assert f.status == "warn" and "VERO_CLAUDE_MODELS" in f.fix


def test_endpoint_key_read_from_named_variable(base: Settings) -> None:
    ep = OpenAICompatEndpoint(
        name="openrouter",
        base_url="https://openrouter.ai/api/v1",
        models=["m"],
        api_key_env="OPENROUTER_API_KEY",
    )
    s = _with(base, openai_compat=[ep])
    name = "Model endpoint 'openrouter'"
    missing = _one(doctor.check_keys(s, {}), name)
    assert missing.status == "fail" and "OPENROUTER_API_KEY" in missing.fix
    quoted = _one(doctor.check_keys(s, {"OPENROUTER_API_KEY": "'abc'"}), name)
    assert quoted.status == "fail" and "quotes" in quoted.detail
    assert _one(doctor.check_keys(s, {"OPENROUTER_API_KEY": "abc"}), name).status == "ok"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_secret_key_file(base: Settings) -> None:
    assert _one(doctor.check_keys(base, {}), "Secret key").status == "skip"
    base.data_dir.mkdir(parents=True)
    key = base.data_dir / "secret.key"
    key.write_text("k")
    key.chmod(0o644)
    loose = _one(doctor.check_keys(base, {}), "Secret key")
    assert loose.status == "warn" and "chmod 600" in loose.fix
    key.chmod(0o600)
    assert _one(doctor.check_keys(base, {}), "Secret key").status == "ok"
    env_key = _with(base, secret_key=SecretStr("x" * 44))
    assert "not in backups" in _one(doctor.check_keys(env_key, {}), "Secret key").detail


# -- voice -------------------------------------------------------------------------------


def test_voice_off_by_default_warns_with_fix(base: Settings) -> None:
    findings = doctor.check_voice(base)
    hearing = _one(findings, "Hearing you")
    assert hearing.status == "warn" and "VERO_VOICE_STT=elevenlabs" in hearing.fix
    assert _one(findings, "Vero's voice").status == "ok"  # the device's voices
    assert _one(findings, "Hey Vero").status == "warn"  # needs speech to text


def test_elevenlabs_needs_a_key(base: Settings) -> None:
    s = _with(base, voice_stt="elevenlabs", voice_tts="elevenlabs")
    findings = doctor.check_voice(s)
    assert _one(findings, "Hearing you").status == "fail"
    assert "VERO_ELEVENLABS_API_KEY" in _one(findings, "Vero's voice").fix


def test_elevenlabs_key_shape_and_voice_id(base: Settings) -> None:
    s = _with(
        base,
        voice_stt="elevenlabs",
        voice_tts="elevenlabs",
        elevenlabs_api_key=SecretStr(EL_KEY + " "),
    )
    f = _one(doctor.check_voice(s), "Hearing you")
    assert f.status == "fail" and "spaces" in f.detail and EL_KEY not in f.detail
    s = _with(s, elevenlabs_api_key=SecretStr(EL_KEY))
    findings = doctor.check_voice(s)
    assert _one(findings, "Hearing you").status == "ok"
    no_voice = _one(findings, "Vero's voice")  # Vero's default ElevenLabs voice
    assert no_voice.status == "ok" and "Eric" in no_voice.detail
    assert "VERO_ELEVENLABS_VOICE_ID" in no_voice.detail
    # The key is set but replies still use the device's voices: say how to switch.
    browser = _one(doctor.check_voice(_with(s, voice_tts="browser")), "Vero's voice")
    assert browser.status == "warn" and "VERO_VOICE_TTS=elevenlabs" in browser.fix
    findings = doctor.check_voice(_with(s, elevenlabs_voice_id="abc123"))
    assert _one(findings, "Vero's voice").status == "ok"
    assert _one(findings, "Hey Vero").status == "ok"


def test_openai_voice_needs_key_only_for_hosted_services(base: Settings) -> None:
    hosted = _with(base, voice_stt="openai", voice_tts="openai")
    findings = doctor.check_voice(hosted)
    assert _one(findings, "Hearing you").status == "fail"
    assert _one(findings, "Vero's voice").status == "fail"
    local = _with(hosted, voice_stt_url="http://whisper:8000/v1", voice_tts_url="http://kokoro/v1")
    findings = doctor.check_voice(local)
    assert _one(findings, "Hearing you").status == "ok"
    assert _one(findings, "Vero's voice").status == "ok"


def test_fake_voice_outside_tests_fails(base: Settings) -> None:
    findings = doctor.check_voice(_with(base, voice_stt="fake", voice_tts="fake"))
    assert _one(findings, "Hearing you").status == "fail"
    assert _one(findings, "Vero's voice").status == "fail"


def test_missing_wake_model(base: Settings, tmp_path: Path) -> None:
    s = _with(base, voice_wake_model=tmp_path / "nope.onnx")
    assert _one(doctor.check_voice(s), "Hey Vero").status == "fail"
    assert _one(doctor.check_voice(_with(base, voice_wake=False)), "Hey Vero").status == "skip"


# -- search ------------------------------------------------------------------------------


def test_search_off_warns_with_searxng_fix(base: Settings) -> None:
    (f,) = doctor.check_search(base)
    assert f.status == "warn" and "VERO_SEARXNG_URL=http://searxng:8080" in f.fix


def test_search_provider_without_its_setting_fails(base: Settings) -> None:
    (f,) = doctor.check_search(_with(base, search_provider="searxng"))
    assert f.status == "fail" and "VERO_SEARXNG_URL" in f.detail
    (f,) = doctor.check_search(_with(base, search_provider="brave"))
    assert f.status == "fail" and "BRAVE_API_KEY" in f.fix
    (f,) = doctor.check_search(_with(base, search_provider="tavily"))
    assert f.status == "fail" and "TAVILY_API_KEY" in f.fix


def test_search_configured(base: Settings) -> None:
    s = _with(base, search_provider="searxng", searxng_url="http://searxng:8080")
    assert doctor.check_search(s)[0].status == "ok"
    s = _with(base, search_provider="brave", brave_api_key=SecretStr("BSA" + "k" * 28))
    assert doctor.check_search(s)[0].status == "ok"
    s = _with(base, search_provider="tavily", tavily_api_key=SecretStr("wrong-" + "k" * 20))
    (f,) = doctor.check_search(s)
    assert f.status == "fail" and "tvly-" in f.detail


# -- backups -----------------------------------------------------------------------------


def test_backups_off_warns(base: Settings) -> None:
    (f,) = doctor.check_backups(base)
    assert f.status == "warn" and "VERO_BACKUP_KEY" in f.fix


def test_backup_folder_inside_data_folder_and_none_yet(base: Settings) -> None:
    s = _with(base, backup_key=SecretStr(BACKUP_KEY))
    findings = doctor.check_backups(s)
    assert _one(findings, "Backup folder").status == "warn"  # default: <data>/backups
    latest = _one(findings, "Latest backup")
    assert latest.status == "warn" and "vero backup" in latest.fix


def test_backup_folder_not_writable(base: Settings, tmp_path: Path) -> None:
    blocker = tmp_path / "a-file"
    blocker.write_text("x")
    s = _with(base, backup_key=SecretStr(BACKUP_KEY), backup_dir=blocker / "backups")
    assert _one(doctor.check_backups(s), "Backup folder").status == "fail"


def test_recent_and_stale_backups(base: Settings, tmp_path: Path) -> None:
    s = _with(base, backup_key=SecretStr(BACKUP_KEY), backup_dir=tmp_path / "elsewhere")
    _make_db(s)
    result = backup.backup(s)
    findings = doctor.check_backups(s)
    assert _one(findings, "Backup folder").status == "ok"
    latest = _one(findings, "Latest backup")
    assert latest.status == "ok" and result.path.name in latest.detail
    later = datetime.now(UTC) + timedelta(days=3)  # daily backups, none for 3 days
    stale = _one(doctor.check_backups(s, now=later), "Latest backup")
    assert stale.status == "warn" and "failing" in stale.detail
    by_hand = _with(s, backup_interval_hours=0)
    assert _one(doctor.check_backups(by_hand, now=later), "Latest backup").status == "ok"


# -- live --------------------------------------------------------------------------------


def _network(anthropic: int = 200, search: int = 200, hits: int = 2) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.anthropic.com":
            assert request.headers["x-api-key"] == CLAUDE_KEY
            return httpx.Response(anthropic, json={"data": []})
        if request.url.host == "searxng":
            assert request.url.params["format"] == "json"
            results = [{"title": "t", "url": f"https://e.com/{i}"} for i in range(hits)]
            return httpx.Response(search, json={"results": results})
        raise AssertionError(f"unexpected request to {request.url}")

    return httpx.MockTransport(handle)


@pytest.fixture
def searching(base: Settings) -> Settings:
    return _with(base, search_provider="searxng", searxng_url="http://searxng:8080")


async def test_live_all_good(searching: Settings) -> None:
    findings = await doctor.live_checks(searching, _network())
    assert _one(findings, "Claude API key (live)").status == "ok"
    assert _one(findings, "Web search (live)").status == "ok"


async def test_live_refused_key(searching: Settings) -> None:
    findings = await doctor.live_checks(searching, _network(anthropic=401))
    f = _one(findings, "Claude API key (live)")
    assert f.status == "fail" and "refused" in f.detail and CLAUDE_KEY not in f.detail


async def test_live_searxng_without_json(searching: Settings) -> None:
    f = _one(await doctor.live_checks(searching, _network(search=403)), "Web search (live)")
    assert f.status == "fail" and "formats" in f.fix


async def test_live_search_finds_nothing(searching: Settings) -> None:
    f = _one(await doctor.live_checks(searching, _network(hits=0)), "Web search (live)")
    assert f.status == "warn"


async def test_live_unreachable(searching: Settings) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    findings = await doctor.live_checks(searching, httpx.MockTransport(down))
    assert _one(findings, "Claude API key (live)").status == "fail"
    f = _one(findings, "Web search (live)")
    assert f.status == "fail" and "--profile search" in f.fix


async def test_live_backup_verify(base: Settings, tmp_path: Path) -> None:
    s = _with(base, backup_key=SecretStr(BACKUP_KEY), backup_dir=tmp_path / "b")
    _make_db(s)
    backup.backup(s)
    f = _one(await doctor.live_checks(s, _network()), "Latest backup (live)")
    assert f.status == "ok"
    wrong = _with(s, backup_key=SecretStr("another long passphrase"))
    f = _one(await doctor.live_checks(wrong, _network()), "Latest backup (live)")
    assert f.status == "fail" and "VERO_BACKUP_KEY" in f.fix


# -- the whole run -----------------------------------------------------------------------


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Only the settings a test sets: nothing from the machine running the tests."""
    for name in list(os.environ):
        if name.startswith("VERO_") or name.endswith("_API_KEY"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("VERO_DATA_DIR", str(tmp_path / "data"))


@pytest.mark.usefixtures("clean_env")
def test_run_report_and_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    out = io.StringIO()
    assert doctor.run(stream=out) == 1  # no Claude key
    text = out.getvalue()
    for area in ("Keys", "Voice", "Search", "Backups"):
        assert f"\n{area}\n" in text
    assert "[FAIL] Claude API key" in text and "Fix: Get a key" in text
    assert "1 problem(s) to fix" in text

    monkeypatch.setenv("ANTHROPIC_API_KEY", CLAUDE_KEY)
    out = io.StringIO()
    assert doctor.run(stream=out) == 0  # warnings only
    text = out.getvalue()
    assert "Vero will run" in text and "--live" in text
    assert CLAUDE_KEY not in text


@pytest.mark.usefixtures("clean_env")
def test_run_never_prints_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", f'"{CLAUDE_KEY}"')
    monkeypatch.setenv("VERO_VOICE_STT", "elevenlabs")
    monkeypatch.setenv("VERO_ELEVENLABS_API_KEY", f" {EL_KEY}")
    monkeypatch.setenv("VERO_SEARCH_PROVIDER", "brave")
    monkeypatch.setenv("BRAVE_API_KEY", "'BSAsecretsecretsecret'")
    out = io.StringIO()
    assert doctor.run(stream=out) == 1
    text = out.getvalue()
    for secret in (CLAUDE_KEY, EL_KEY, "BSAsecretsecretsecret"):
        assert secret not in text
    assert text.count("[FAIL]") == 3


@pytest.mark.usefixtures("clean_env")
def test_settings_vero_cannot_start_with(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERO_BACKUP_KEY", "short-secret")
    monkeypatch.setenv("VERO_SEARCH_PROVIDER", "google")
    out = io.StringIO()
    assert doctor.run(stream=out) == 1
    text = " ".join(out.getvalue().split())  # unwrapped
    assert "[FAIL] VERO_BACKUP_KEY" in text and "16 characters" in text
    assert "[FAIL] VERO_SEARCH_PROVIDER" in text
    assert "short-secret" not in text


@pytest.mark.usefixtures("clean_env")
def test_env_file(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    compat = [
        {
            "name": "openrouter",
            "base_url": "https://openrouter.ai/api/v1",
            "models": ["m"],
            "api_key_env": "OPENROUTER_API_KEY",
        }
    ]
    env.write_text(
        f"ANTHROPIC_API_KEY={CLAUDE_KEY}\n"
        f"VERO_OPENAI_COMPAT={json.dumps(compat)}\n"
        "OPENROUTER_API_KEY=or-key\n"
        "VERO_SEARCH_PROVIDER=searxng\n"
        "VERO_SEARXNG_URL=http://searxng:8080\n"
    )
    out = io.StringIO()
    assert doctor.run(env_file=env, stream=out) == 0, out.getvalue()
    text = out.getvalue()
    assert "[OK  ] Claude API key" in text and "[OK  ] Web search" in text
    assert "[OK  ] Model endpoint 'openrouter'" in text
    assert doctor.run(env_file=tmp_path / "missing.env", stream=io.StringIO()) == 2


@pytest.mark.usefixtures("clean_env")
def test_cli_runs_doctor(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_run(live: bool, env_file: Path | None) -> int:
        seen.update(live=live, env_file=env_file)
        return 0

    monkeypatch.setattr(doctor, "run", fake_run)
    assert cli.main(["doctor", "--live", "--env-file", "x.env"]) == 0
    assert seen == {"live": True, "env_file": Path("x.env")}
