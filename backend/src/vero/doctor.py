"""`vero doctor`: check this server's setup and say how to fix what is wrong. Run it where
Vero runs, so it sees the same settings:

    docker compose exec api vero doctor            # settings and files only: free, offline
    docker compose exec api vero doctor --live     # also asks Anthropic, the search service
                                                   # and the newest backup whether they work

It checks four areas: keys (Claude and the other models), voice, web search and backups.
Every problem comes with the fix, written as the setting to change. Keys and passphrases
are never printed: at most their length and what is wrong with how they are written.

`--live` makes one free call to Anthropic (the model list), one web search (Brave and
Tavily count it against your plan) and decrypts the newest backup on this machine. For the
voice services, `vero voicecheck` speaks and listens for real (a few cents).

Exit status: 0 when nothing failed (warnings are fine), 1 otherwise.
"""

from __future__ import annotations

import asyncio
import os
import sys
import textwrap
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, TextIO

import httpx
from pydantic import SecretStr, ValidationError

from vero.config import DEFAULT_ELEVENLABS_VOICE_NAME, Settings
from vero.security.redact import redact

Status = Literal["ok", "warn", "fail", "skip"]
AREAS = ("Settings", "Keys", "Voice", "Search", "Backups")
ANTHROPIC_MODELS_URL = "https://api.anthropic.com/v1/models"
TIMEOUT = 15.0
WIDTH = 100


@dataclass(frozen=True)
class Finding:
    area: str
    name: str
    status: Status
    detail: str
    fix: str = ""


# -- helpers ----------------------------------------------------------------------------


def _secret(value: SecretStr | None) -> str:
    return value.get_secret_value() if value is not None else ""


def key_problems(raw: str, prefix: str | None = None, label: str = "key") -> list[str]:
    """What is wrong with how a key is written, without showing it. These are the slips
    (a pasted space or line break, quotes from a .env editor, the wrong service's key)
    that turn a good key into a 401."""
    notes = []
    if raw != raw.strip():
        notes.append("has spaces or a line break around it: remove them")
    bare = raw.strip()
    if bare and (bare[0] in "\"'" or bare[-1] in "\"'"):
        notes.append("has quotes around it: remove them")
    if prefix and not bare.strip("\"'").startswith(prefix):
        notes.append(f"doesn't start with {prefix} like {label}")
    return notes


def _env_name(settings_cls: type[Settings], field: str) -> str:
    """The environment variable a setting is read from (its alias when it has one)."""
    info = settings_cls.model_fields.get(field)
    alias = getattr(info, "validation_alias", None) if info else None
    choices = getattr(alias, "choices", None)
    if choices:
        return str(choices[0])
    return f"VERO_{field.upper()}"


def settings_errors(exc: ValidationError) -> list[Finding]:
    """Turn a settings error into findings. The bad value itself is never shown: it may
    be a key or a passphrase."""
    out = []
    for err in exc.errors():
        loc = err.get("loc") or ("?",)
        field = str(loc[0])
        env = field if field.isupper() else _env_name(Settings, field)
        msg = str(err.get("msg", "invalid")).removeprefix("Value error, ")
        out.append(
            Finding(
                "Settings",
                env,
                "fail",
                f"Vero can't start with this value: {msg}",
                f"Correct or remove {env} in .env, then restart (docker compose up -d).",
            )
        )
    return out


def _writable_dir(path: Path) -> tuple[bool, str]:
    """Can files be written in this folder (or, if it doesn't exist yet, created there)?"""
    probe = path
    while not probe.exists():
        if probe.parent == probe:
            return False, "no part of the path exists"
        probe = probe.parent
    if not probe.is_dir():
        return False, f"{probe} is a file, not a folder"
    if not os.access(probe, os.W_OK | os.X_OK):
        return False, f"{probe} isn't writable by this user"
    return True, "" if probe == path else f"will be created inside {probe}"


# -- keys -------------------------------------------------------------------------------


def check_keys(settings: Settings, env: Mapping[str, str]) -> list[Finding]:
    out: list[Finding] = []
    area = "Keys"
    key = _secret(settings.anthropic_api_key)
    provider = settings.default_model.partition(":")[0]
    endpoints = {ep.name: ep for ep in settings.openai_compat}

    # Claude key.
    if not key.strip():
        needed = provider == "claude"
        out.append(
            Finding(
                area,
                "Claude API key",
                "fail" if needed else "warn",
                "ANTHROPIC_API_KEY is empty"
                + (": Claude, the default model, can't answer" if needed else ""),
                "Get a key at https://console.anthropic.com/settings/keys and set "
                "ANTHROPIC_API_KEY=sk-ant-... in .env, then restart.",
            )
        )
    else:
        notes = key_problems(key, "sk-ant-", "an Anthropic key")
        if notes:
            out.append(
                Finding(
                    area,
                    "Claude API key",
                    "fail",
                    f"ANTHROPIC_API_KEY ({len(key)} characters) " + "; ".join(notes),
                    "Paste the key again in .env as ANTHROPIC_API_KEY=sk-ant-... with "
                    "nothing around it, then restart.",
                )
            )
        else:
            out.append(Finding(area, "Claude API key", "ok", f"set ({len(key)} characters)"))

    # Default model: a provider and model this server offers.
    model = settings.default_model.partition(":")[2]
    known: dict[str, list[str]] = {"claude": settings.claude_models}
    known.update({name: ep.models for name, ep in endpoints.items()})
    if settings.enable_fake_provider:
        known["fake"] = [model]
    if provider not in known:
        names = ", ".join(sorted(known))
        out.append(
            Finding(
                area,
                "Default model",
                "fail",
                f"VERO_DEFAULT_MODEL={settings.default_model}: no provider named "
                f"{provider!r} (this server has: {names})",
                "Set VERO_DEFAULT_MODEL to <provider>:<model>, e.g. claude:claude-sonnet-5-5.",
            )
        )
    elif model not in known[provider]:
        out.append(
            Finding(
                area,
                "Default model",
                "warn",
                f"{settings.default_model} isn't in the {provider} model list, so the "
                "picker won't offer it",
                "Add it to "
                + ("VERO_CLAUDE_MODELS" if provider == "claude" else "the endpoint's models")
                + " or pick one of: "
                + ", ".join(known[provider]),
            )
        )
    else:
        out.append(Finding(area, "Default model", "ok", settings.default_model))

    # Other models (Ollama, OpenRouter, ...): their key is read from a named variable.
    for ep in settings.openai_compat:
        name = f"Model endpoint {ep.name!r}"
        if ep.api_key_env and not env.get(ep.api_key_env, "").strip():
            out.append(
                Finding(
                    area,
                    name,
                    "fail",
                    f"its key is read from {ep.api_key_env}, which is empty",
                    f"Set {ep.api_key_env}=... in .env (the endpoint's API key), then restart.",
                )
            )
        elif ep.api_key_env and key_problems(env[ep.api_key_env]):
            notes = key_problems(env[ep.api_key_env])
            out.append(
                Finding(
                    area,
                    name,
                    "fail",
                    f"{ep.api_key_env} " + "; ".join(notes),
                    f"Paste the key again in .env as {ep.api_key_env}=... with nothing around it.",
                )
            )
        else:
            detail = f"{len(ep.models)} model(s) at {ep.base_url}"
            out.append(Finding(area, name, "ok", detail))

    # The key that encrypts secrets kept in the database (2FA seeds, connection tokens).
    secret_file = settings.data_dir / "secret.key"
    if settings.secret_key is not None:
        out.append(
            Finding(
                area,
                "Secret key",
                "ok",
                "VERO_SECRET_KEY is set (it is not in backups: keep a copy off this server)",
            )
        )
    elif secret_file.is_file():
        mode = secret_file.stat().st_mode & 0o777
        if os.name != "nt" and mode & 0o077:
            out.append(
                Finding(
                    area,
                    "Secret key",
                    "warn",
                    f"{secret_file} can be read by other users (mode {mode:o})",
                    f"chmod 600 {secret_file}",
                )
            )
        else:
            out.append(Finding(area, "Secret key", "ok", f"in {secret_file} (and in backups)"))
    else:
        out.append(
            Finding(
                area,
                "Secret key",
                "skip",
                "not made yet: Vero creates data/secret.key at first start",
            )
        )
    return out


# -- voice ------------------------------------------------------------------------------


def check_voice(settings: Settings) -> list[Finding]:
    out: list[Finding] = []
    area = "Voice"
    el_key = _secret(settings.elevenlabs_api_key)

    def eleven_key(own: SecretStr | None, what: str) -> Finding | None:
        raw = el_key or _secret(own)
        if not raw.strip():
            return Finding(
                area,
                what,
                "fail",
                "set to elevenlabs, but VERO_ELEVENLABS_API_KEY is empty",
                "Create a key at https://elevenlabs.io/app/settings/api-keys (with Speech to "
                "Text and Text to Speech access) and set VERO_ELEVENLABS_API_KEY=sk_... in .env.",
            )
        notes = key_problems(raw, "sk_", "an ElevenLabs key")
        if notes:
            return Finding(
                area,
                what,
                "fail",
                f"the ElevenLabs key ({len(raw)} characters) " + "; ".join(notes),
                "Paste the key again as VERO_ELEVENLABS_API_KEY=sk_... with nothing around it.",
            )
        return None

    # Hearing you (speech to text): the mic, Call Vero and Hey Vero all need it.
    stt = settings.voice_stt
    if stt == "off":
        out.append(
            Finding(
                area,
                "Hearing you",
                "warn",
                "speech to text is off: the mic, Call Vero and Hey Vero won't work",
                "Set VERO_VOICE_STT=elevenlabs (with VERO_ELEVENLABS_API_KEY) or "
                "VERO_VOICE_STT=openai (with VERO_VOICE_STT_API_KEY, or VERO_VOICE_STT_URL "
                "for a local Whisper server).",
            )
        )
    elif stt == "elevenlabs":
        bad = eleven_key(settings.voice_stt_api_key, "Hearing you")
        live = " with live words" if settings.elevenlabs_live else ""
        out.append(bad or Finding(area, "Hearing you", "ok", f"ElevenLabs Scribe{live}"))
    elif stt == "openai":
        needs_key = "api.openai.com" in settings.voice_stt_url or "groq.com" in (
            settings.voice_stt_url
        )
        if needs_key and not _secret(settings.voice_stt_api_key).strip():
            out.append(
                Finding(
                    area,
                    "Hearing you",
                    "fail",
                    f"{settings.voice_stt_url} needs a key and VERO_VOICE_STT_API_KEY is empty",
                    "Set VERO_VOICE_STT_API_KEY=... in .env, or point VERO_VOICE_STT_URL at "
                    "a local Whisper server.",
                )
            )
        else:
            detail = f"{settings.voice_stt_model} at {settings.voice_stt_url}"
            out.append(Finding(area, "Hearing you", "ok", detail))
    elif not settings.enable_fake_provider:
        out.append(
            Finding(
                area,
                "Hearing you",
                "fail",
                "VERO_VOICE_STT=fake is for tests and does nothing here",
                "Set VERO_VOICE_STT=elevenlabs or openai.",
            )
        )
    else:
        out.append(Finding(area, "Hearing you", "ok", "test voice (fake)"))

    # Vero's voice (text to speech).
    tts = settings.voice_tts
    if tts == "off":
        out.append(
            Finding(
                area,
                "Vero's voice",
                "warn",
                "replies are never read aloud",
                "Set VERO_VOICE_TTS=browser (the device's own voices) or elevenlabs.",
            )
        )
    elif tts == "browser":
        if el_key.strip():
            # The key is there already: one line away from a lifelike voice.
            out.append(
                Finding(
                    area,
                    "Vero's voice",
                    "warn",
                    "the device's own voices (they can sound robotic)",
                    "Your ElevenLabs key is set, so for a natural voice set "
                    "VERO_VOICE_TTS=elevenlabs in .env and restart Vero.",
                )
            )
        else:
            out.append(Finding(area, "Vero's voice", "ok", "the device's own voices"))
    elif tts == "elevenlabs":
        bad = eleven_key(settings.voice_tts_api_key, "Vero's voice")
        if bad:
            out.append(bad)
        elif not settings.elevenlabs_voice_id.strip():
            out.append(
                Finding(
                    area,
                    "Vero's voice",
                    "ok",
                    f"ElevenLabs, voice {DEFAULT_ELEVENLABS_VOICE_NAME} (Vero's default). "
                    "To pick another, copy its voice ID in ElevenLabs > Voices and set "
                    "VERO_ELEVENLABS_VOICE_ID=... in .env",
                )
            )
        else:
            out.append(Finding(area, "Vero's voice", "ok", "ElevenLabs, your chosen voice"))
    elif tts == "openai":
        needs_key = "api.openai.com" in settings.voice_tts_url
        if needs_key and not _secret(settings.voice_tts_api_key).strip():
            out.append(
                Finding(
                    area,
                    "Vero's voice",
                    "fail",
                    "OpenAI text to speech needs a key and VERO_VOICE_TTS_API_KEY is empty",
                    "Set VERO_VOICE_TTS_API_KEY=... in .env, or VERO_VOICE_TTS=browser.",
                )
            )
        else:
            detail = f"{settings.voice_tts_voice} ({settings.voice_tts_model})"
            out.append(Finding(area, "Vero's voice", "ok", detail))
    elif not settings.enable_fake_provider:
        out.append(
            Finding(
                area,
                "Vero's voice",
                "fail",
                "VERO_VOICE_TTS=fake is for tests and does nothing here",
                "Set VERO_VOICE_TTS=browser or elevenlabs.",
            )
        )
    else:
        out.append(Finding(area, "Vero's voice", "ok", "test voice (fake)"))

    # "Hey Vero".
    if not settings.voice_wake:
        out.append(Finding(area, "Hey Vero", "skip", "turned off (VERO_VOICE_WAKE=false)"))
    else:
        path = settings.wake_model_path
        if path is None or not path.is_file():
            out.append(
                Finding(
                    area,
                    "Hey Vero",
                    "fail",
                    f"the wake word model {path} doesn't exist",
                    "Fix VERO_VOICE_WAKE_MODEL, or remove it to use the model that ships with "
                    "Vero.",
                )
            )
        elif stt == "off":
            out.append(
                Finding(area, "Hey Vero", "warn", "ready, but it needs speech to text (above)")
            )
        else:
            out.append(Finding(area, "Hey Vero", "ok", path.name))
    return out


# -- search -----------------------------------------------------------------------------


def check_search(settings: Settings) -> list[Finding]:
    area = "Search"
    p = settings.search_provider
    if p == "none":
        return [
            Finding(
                area,
                "Web search",
                "warn",
                "off: Vero can read a link you give it but can't look things up",
                "Easiest: add search to COMPOSE_PROFILES in .env, then set "
                "VERO_SEARCH_PROVIDER=searxng and VERO_SEARXNG_URL=http://searxng:8080. "
                "Or use VERO_SEARCH_PROVIDER=brave with BRAVE_API_KEY, or tavily with "
                "TAVILY_API_KEY.",
            )
        ]
    if p == "searxng":
        if not settings.searxng_url:
            return [
                Finding(
                    area,
                    "Web search",
                    "fail",
                    "VERO_SEARCH_PROVIDER=searxng, but VERO_SEARXNG_URL is empty",
                    "Set VERO_SEARXNG_URL=http://searxng:8080 (the bundled one, with the "
                    "search profile on) or your own SearXNG's address.",
                )
            ]
        return [Finding(area, "Web search", "ok", f"SearXNG at {settings.searxng_url}")]
    env, value = ("BRAVE_API_KEY", settings.brave_api_key)
    url = "https://api-dashboard.search.brave.com/app/keys"
    if p == "tavily":
        env, value, url = ("TAVILY_API_KEY", settings.tavily_api_key, "https://app.tavily.com")
    raw = _secret(value)
    if not raw.strip():
        return [
            Finding(
                area,
                "Web search",
                "fail",
                f"VERO_SEARCH_PROVIDER={p}, but {env} is empty",
                f"Get a key at {url} and set {env}=... in .env, then restart.",
            )
        ]
    notes = key_problems(raw, "tvly-" if p == "tavily" else None, "a Tavily key")
    if notes:
        return [
            Finding(
                area,
                "Web search",
                "fail",
                f"{env} ({len(raw)} characters) " + "; ".join(notes),
                f"Paste the key again as {env}=... with nothing around it.",
            )
        ]
    return [Finding(area, "Web search", "ok", f"{p.capitalize()} ({len(raw)}-character key)")]


# -- backups ----------------------------------------------------------------------------


def check_backups(settings: Settings, now: datetime | None = None) -> list[Finding]:
    from vero.services import backup

    area = "Backups"
    out: list[Finding] = []
    if settings.backup_key is None:
        return [
            Finding(
                area,
                "Encrypted backups",
                "warn",
                "off: nothing is backed up, so a lost disk loses every chat and file",
                "Set VERO_BACKUP_KEY to a passphrase of 16+ characters (keep a copy off this "
                "server) and VERO_BACKUP_DIR to a folder on another disk, then restart.",
            )
        ]
    if not settings.resolved_database_url.startswith("sqlite:///"):
        out.append(
            Finding(
                area,
                "Database",
                "warn",
                "not SQLite: `vero backup` copies the data folder but not this database",
                "Back the database up with its own tool (pg_dump for PostgreSQL).",
            )
        )
    where = settings.resolved_backup_dir
    data = settings.data_dir.resolve()
    ok, why = _writable_dir(where)
    if not ok:
        out.append(
            Finding(
                area,
                "Backup folder",
                "fail",
                f"{where}: {why}",
                "Point VERO_BACKUP_DIR at a folder this server can write (in Docker, mount "
                "a volume there), or fix its owner and permissions.",
            )
        )
    elif where == data or data in where.parents:
        out.append(
            Finding(
                area,
                "Backup folder",
                "warn",
                f"{where} is inside the data folder: one lost disk loses the backups too",
                "Set VERO_BACKUP_DIR to a folder on another disk (in Docker, mount one there).",
            )
        )
    else:
        out.append(Finding(area, "Backup folder", "ok", str(where) + (f" ({why})" if why else "")))

    found = backup.archives(where)
    hours = settings.backup_interval_hours
    schedule = f"every {hours} h" if hours else "by hand only (VERO_BACKUP_INTERVAL_HOURS=0)"
    if not found:
        out.append(
            Finding(
                area,
                "Latest backup",
                "warn",
                f"none yet ({schedule})",
                "Make one now: docker compose exec api vero backup",
            )
        )
        return out
    last = found[-1]
    when = datetime.fromtimestamp(last.stat().st_mtime, UTC)
    age = (now or datetime.now(UTC)) - when
    age_text = _age(age)
    if hours and age > timedelta(hours=hours * 2):
        out.append(
            Finding(
                area,
                "Latest backup",
                "warn",
                f"{last.name} is {age_text} old, but backups run {schedule}: they may be failing",
                "Look for backup.failed in Settings > Security (or the api log), and try "
                "docker compose exec api vero backup",
            )
        )
    else:
        out.append(
            Finding(
                area,
                "Latest backup",
                "ok",
                f"{last.name}, {age_text} ago ({len(found)} kept, {schedule})",
            )
        )
    return out


def _age(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    if minutes < 90:
        return f"{max(minutes, 0)} min"
    if minutes < 48 * 60:
        return f"{minutes // 60} h"
    return f"{minutes // (24 * 60)} days"


# -- live checks ------------------------------------------------------------------------


async def _live_claude(
    settings: Settings, transport: httpx.AsyncBaseTransport | None
) -> Finding | None:
    key = _secret(settings.anthropic_api_key).strip()
    if not key:
        return None
    name = "Claude API key (live)"
    try:
        async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT, trust_env=True) as c:
            r = await c.get(
                ANTHROPIC_MODELS_URL,
                headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                params={"limit": 1},
            )
    except httpx.HTTPError as exc:
        return Finding(
            "Keys",
            name,
            "fail",
            f"can't reach api.anthropic.com ({type(exc).__name__})",
            "Check this server's internet connection, DNS and any proxy or firewall.",
        )
    if r.status_code == 200:
        return Finding("Keys", name, "ok", "Anthropic accepted the key")
    if r.status_code in (401, 403):
        return Finding(
            "Keys",
            name,
            "fail",
            f"Anthropic refused the key ({r.status_code})",
            "The key was deleted or mistyped: make a new one at "
            "https://console.anthropic.com/settings/keys and set ANTHROPIC_API_KEY.",
        )
    return Finding(
        "Keys",
        name,
        "warn",
        f"Anthropic answered {r.status_code}",
        "Try again in a minute; if it stays, see https://status.anthropic.com",
    )


async def _live_search(
    settings: Settings, transport: httpx.AsyncBaseTransport | None
) -> Finding | None:
    from vero.agent.tools.web import search_backend
    from vero.net.search import BraveSearch, SearxngSearch, TavilySearch

    backend = search_backend(settings)
    if backend is None:
        return None
    if transport is not None:  # tests: the same backend, through a stand-in network
        if isinstance(backend, SearxngSearch):
            backend = SearxngSearch(backend.base_url, transport)
        elif isinstance(backend, BraveSearch):
            backend = BraveSearch(backend._key, transport)
        elif isinstance(backend, TavilySearch):
            backend = TavilySearch(backend._key, transport)
    name = "Web search (live)"
    try:
        hits = await backend.search("weather", 3)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code in (401, 403) and backend.name == "searxng":
            fix = (
                "SearXNG refuses JSON: add json under search.formats in its settings.yml "
                "(the bundled deploy/searxng/settings.yml has it)."
            )
        elif code in (401, 403):
            fix = f"The {backend.name} key was refused: make a new one and set it in .env."
        elif code == 429:
            fix = "The search plan's limit is used up, or it's rate limiting: try later."
        else:
            fix = "Try again in a minute; check the search service's status."
        return Finding("Search", name, "fail", f"{backend.name} answered {code}", fix)
    except (httpx.HTTPError, ValueError) as exc:
        fix = "Check the address and that the service is running"
        if backend.name == "searxng":
            fix += " (docker compose --profile search up -d)"
        return Finding("Search", name, "fail", f"{backend.name}: {type(exc).__name__}", fix + ".")
    if not hits:
        return Finding(
            "Search",
            name,
            "warn",
            f"{backend.name} answered but found nothing",
            "Its search engines may all be blocked or failing: check its own logs.",
        )
    return Finding("Search", name, "ok", f"{backend.name} returned {len(hits)} result(s)")


def _live_backup(settings: Settings) -> Finding | None:
    from vero.services import backup

    if settings.backup_key is None:
        return None
    found = backup.archives(settings.resolved_backup_dir)
    if not found:
        return None
    name = "Latest backup (live)"
    try:
        files = backup.verify(settings, found[-1])
    except backup.BackupError as exc:
        return Finding(
            "Backups",
            name,
            "fail",
            f"{found[-1].name} doesn't decrypt or check out: {exc}",
            "If VERO_BACKUP_KEY changed, older backups need the old passphrase. Make a new "
            "backup now (vero backup) and keep the passphrase off this server.",
        )
    return Finding("Backups", name, "ok", f"{found[-1].name} decrypts: database and {files} files")


async def live_checks(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> list[Finding]:
    found = [
        await _live_claude(settings, transport),
        await _live_search(settings, transport),
        await asyncio.to_thread(_live_backup, settings),
    ]
    return [f for f in found if f is not None]


# -- running ----------------------------------------------------------------------------


def collect(
    settings: Settings, env: Mapping[str, str], now: datetime | None = None
) -> list[Finding]:
    checks: list[Callable[[], list[Finding]]] = [
        lambda: check_keys(settings, env),
        lambda: check_voice(settings),
        lambda: check_search(settings),
        lambda: check_backups(settings, now),
    ]
    out: list[Finding] = []
    for check in checks:
        try:
            out += check()
        except Exception as exc:  # a broken check must not hide the others
            out.append(Finding("Settings", "doctor", "fail", f"a check crashed: {exc!r}"))
    return out


def _wrap(text: str, indent: int) -> str:
    """Wrap long lines, never inside a URL, a setting or a command."""
    return textwrap.fill(
        text,
        WIDTH,
        subsequent_indent=" " * indent,
        break_long_words=False,
        break_on_hyphens=False,
    )


def report(findings: list[Finding], stream: TextIO, live: bool = True) -> int:
    marks = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL", "skip": "SKIP"}
    print("Vero doctor", file=stream)
    for area in AREAS:
        mine = [f for f in findings if f.area == area]
        if not mine:
            continue
        print(f"\n{area}", file=stream)
        for f in mine:
            line = f"  [{marks[f.status]}] {f.name}: {redact(f.detail)}"
            print(_wrap(line, 9), file=stream)
            if f.fix and f.status in ("fail", "warn"):
                fix = f"         Fix: {redact(f.fix)}"
                print(_wrap(fix, 14), file=stream)
    fails = sum(f.status == "fail" for f in findings)
    warns = sum(f.status == "warn" for f in findings)
    if fails:
        summary = f"{fails} problem(s) to fix" + (f", {warns} warning(s)" if warns else "")
        summary += ". Fix them, restart (docker compose up -d), then run vero doctor again."
    elif warns:
        summary = f"Vero will run. {warns} warning(s): optional, but worth a look."
    else:
        summary = "All good."
    print(f"\n{summary}", file=stream)
    if not live and not fails:
        print("Settings and files only: add --live to also try the services.", file=stream)
    return 1 if fails else 0


def run(
    live: bool = False,
    env_file: Path | None = None,
    stream: TextIO | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    now: datetime | None = None,
) -> int:
    stream = stream or sys.stdout
    env: dict[str, str] = dict(os.environ)
    if env_file is not None:
        if not env_file.is_file():
            print(f"Error: {env_file} doesn't exist.", file=sys.stderr)
            return 2
        from dotenv import dotenv_values

        env = {k: v or "" for k, v in dotenv_values(env_file).items()} | env
    try:
        settings = Settings(_env_file=env_file) if env_file else Settings()
    except ValidationError as exc:
        return report(settings_errors(exc), stream)
    findings = collect(settings, env, now)
    if live:
        findings += asyncio.run(live_checks(settings, transport))
    return report(findings, stream, live)
