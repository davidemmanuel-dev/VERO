"""Encrypted backups (Ops 5): backup -> restore round-trip, refusal of wrong keys, edited,
cut-short or unsafe archives, restore only into an empty folder, schedule and pruning, CLI."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from tests.conftest import BASE, OWNER, with_csrf
from vero import cli
from vero.config import Settings
from vero.main import create_app
from vero.services import backup
from vero.services.backup import BackupError

KEY = "a long backup passphrase"
NOTE = b"tomatoes go in after the last frost"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"backup_key": SecretStr(KEY)})


def _with_key(settings: Settings, key: str | None) -> Settings:
    return settings.model_copy(update={"backup_key": SecretStr(key) if key else None})


def _usernames(db_file: Path) -> list[str]:
    with sqlite3.connect(db_file) as con:
        return [r[0] for r in con.execute("SELECT username FROM users")]


def _make_data(settings: Settings) -> None:
    uploads = settings.data_dir / "uploads" / "u1"
    uploads.mkdir(parents=True, exist_ok=True)
    (uploads / "note.txt").write_bytes(NOTE)


def test_backup_and_restore_round_trip(
    app: FastAPI, owner: TestClient, settings: Settings, tmp_path: Path
) -> None:
    _make_data(settings)
    result = backup.backup(settings)
    assert result.path.parent == settings.resolved_backup_dir
    assert backup.NAME.match(result.path.name) and result.files >= 1
    raw = result.path.read_bytes()
    assert raw.startswith(backup.MAGIC)
    assert NOTE not in raw and b"owner" not in raw and b"SQLite format" not in raw  # encrypted

    target = tmp_path / "restored"
    files = backup.restore(settings, result.path, target)
    assert files == result.files
    assert _usernames(target / "vero.db") == ["owner"]
    assert (target / "uploads" / "u1" / "note.txt").read_bytes() == NOTE
    assert backup.verify(settings, result.path) == result.files

    # A second backup doesn't hold the first: the backup folder is left out.
    second = backup.backup(settings)
    again = tmp_path / "again"
    backup.restore(settings, second.path, again)
    assert not (again / "backups").exists()
    assert not list(again.rglob("*.vbak"))


def test_a_restored_folder_runs_vero(
    app: FastAPI, owner: TestClient, settings: Settings, tmp_path: Path
) -> None:
    result = backup.backup(settings)
    target = tmp_path / "restored"
    backup.restore(settings, result.path, target)
    restored = settings.model_copy(update={"data_dir": target, "backup_key": None})
    with TestClient(create_app(restored), base_url=BASE) as c:
        with_csrf(c)
        r = c.post("/api/auth/login", json=OWNER)
        assert r.status_code == 200, r.text
        assert r.json()["user"]["username"] == "owner"


def test_wrong_key_is_refused_and_nothing_is_left(
    app: FastAPI, owner: TestClient, settings: Settings, tmp_path: Path
) -> None:
    result = backup.backup(settings)
    target = tmp_path / "restored"
    with pytest.raises(BackupError, match="Wrong backup key"):
        backup.restore(_with_key(settings, "another long passphrase"), result.path, target)
    assert not target.exists()


@pytest.mark.parametrize("where", ["header", "middle", "end"])
def test_an_edited_backup_is_refused(
    app: FastAPI, owner: TestClient, settings: Settings, tmp_path: Path, where: str
) -> None:
    result = backup.backup(settings)
    data = bytearray(result.path.read_bytes())
    pos = {"header": 12, "middle": len(data) // 2, "end": len(data) - 1}[where]
    data[pos] ^= 0x01
    bad = tmp_path / "bad.vbak"
    bad.write_bytes(bytes(data))
    with pytest.raises(BackupError):
        backup.restore(settings, bad, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


def test_a_cut_short_or_extended_backup_is_refused(
    app: FastAPI, owner: TestClient, settings: Settings, tmp_path: Path
) -> None:
    data = backup.backup(settings).path.read_bytes()
    short = tmp_path / "short.vbak"
    short.write_bytes(data[: len(data) - 100])
    with pytest.raises(BackupError, match=r"cut short|changed"):
        backup.restore(settings, short, tmp_path / "a")
    longer = tmp_path / "longer.vbak"
    longer.write_bytes(data + b"x")
    with pytest.raises(BackupError, match="after its end"):
        backup.restore(settings, longer, tmp_path / "b")
    junk = tmp_path / "junk.vbak"
    junk.write_bytes(b"not a backup at all")
    with pytest.raises(BackupError, match="Not a Vero backup"):
        backup.restore(settings, junk, tmp_path / "c")


def _craft(path: Path, members: list[tuple[str, bytes]], manifest: bool = True) -> None:
    """An archive encrypted with the right key but holding whatever we choose."""
    with path.open("wb") as raw:
        enc = backup._Encrypt(raw, KEY.encode())
        with tarfile.open(fileobj=enc, mode="w|", format=tarfile.PAX_FORMAT) as tar:
            if manifest:
                m = json.dumps({"format": backup.FORMAT, "app": "vero"}).encode()
                info = tarfile.TarInfo("manifest.json")
                info.size = len(m)
                tar.addfile(info, io.BytesIO(m))
            for name, data in members:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        enc.finish()


@pytest.mark.parametrize(
    "name",
    ["files/../../evil.txt", "/etc/evil", "files/C:/evil.txt", "files\\..\\evil.txt", "other/x"],
)
def test_unsafe_paths_are_refused(settings: Settings, tmp_path: Path, name: str) -> None:
    archive = tmp_path / "crafted.vbak"
    _craft(archive, [(name, b"evil")])
    target = tmp_path / "out" / "restored"
    with pytest.raises(BackupError):
        backup.restore(settings, archive, target)
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path / "out" / "evil.txt").exists()
    assert not target.exists()


def test_links_a_second_database_and_a_missing_manifest_are_refused(
    settings: Settings, tmp_path: Path
) -> None:
    link = tmp_path / "link.vbak"
    with link.open("wb") as raw:
        enc = backup._Encrypt(raw, KEY.encode())
        with tarfile.open(fileobj=enc, mode="w|") as tar:
            m = json.dumps({"format": backup.FORMAT, "app": "vero"}).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(m)
            tar.addfile(info, io.BytesIO(m))
            sym = tarfile.TarInfo("files/passwd")
            sym.type, sym.linkname = tarfile.SYMTYPE, "/etc/passwd"
            tar.addfile(sym)
        enc.finish()
    with pytest.raises(BackupError, match="other than a file"):
        backup.restore(settings, link, tmp_path / "a")

    second = tmp_path / "second.vbak"
    _craft(second, [("files/vero.db", b"x")])
    with pytest.raises(BackupError, match="second database"):
        backup.restore(settings, second, tmp_path / "b")

    bare = tmp_path / "bare.vbak"
    _craft(bare, [("files/a.txt", b"x")], manifest=False)
    with pytest.raises(BackupError, match="no manifest"):
        backup.restore(settings, bare, tmp_path / "c")

    nodb = tmp_path / "nodb.vbak"
    _craft(nodb, [("files/a.txt", b"x")])
    with pytest.raises(BackupError, match="no database"):
        backup.restore(settings, nodb, tmp_path / "d")


def test_restore_needs_an_empty_folder_and_keeps_it_empty_on_failure(
    app: FastAPI, owner: TestClient, settings: Settings, tmp_path: Path
) -> None:
    result = backup.backup(settings)
    full = tmp_path / "full"
    full.mkdir()
    (full / "keep.txt").write_text("mine")
    with pytest.raises(BackupError, match="not empty"):
        backup.restore(settings, result.path, full)
    assert (full / "keep.txt").read_text() == "mine"

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(BackupError):
        backup.restore(_with_key(settings, "the wrong passphrase!"), result.path, empty)
    assert empty.is_dir() and not any(empty.iterdir())
    assert backup.restore(settings, result.path, empty) == result.files


def test_backups_are_off_without_a_key(app: FastAPI, owner: TestClient, settings: Settings) -> None:
    off = _with_key(settings, None)
    with pytest.raises(BackupError, match="Backups are off"):
        backup.backup(off)
    assert not backup.due(off)
    assert not off.resolved_backup_dir.exists()
    with pytest.raises(ValidationError, match="at least 16"):
        Settings(data_dir=settings.data_dir, backup_key="short")  # type: ignore[arg-type]


def test_only_sqlite_is_backed_up(settings: Settings) -> None:
    pg = settings.model_copy(update={"database_url": "postgresql://vero@db/vero"})
    with pytest.raises(BackupError, match="pg_dump"):
        backup.backup(pg)


def test_schedule_prunes_and_reports(app: FastAPI, owner: TestClient, settings: Settings) -> None:
    reports: list[tuple[str, dict[str, object]]] = []

    def report(action: str, detail: dict[str, object]) -> None:
        reports.append((action, detail))

    keep2 = settings.model_copy(update={"backup_keep": 2})
    assert backup.due(keep2)
    assert backup.run_scheduled(keep2, report)
    assert reports[-1][0] == "backup.created"
    assert not backup.due(keep2)  # just made one
    assert not backup.run_scheduled(keep2, report)
    later = datetime.now(UTC) + timedelta(hours=keep2.backup_interval_hours)
    assert backup.due(keep2, now=later)

    # Older archives are pruned, newest kept.
    d = keep2.resolved_backup_dir
    for i, stamp in enumerate(("20200101-000000", "20200102-000000", "20200103-000000")):
        p = d / f"vero-backup-{stamp}.vbak"
        p.write_bytes(b"old")
        os.utime(p, (1_600_000_000 + i, 1_600_000_000 + i))
    (d / "notes.txt").write_text("not a backup")
    removed = backup.prune(d, 2)
    assert [p.name for p in removed] == [
        "vero-backup-20200101-000000.vbak",
        "vero-backup-20200102-000000.vbak",
    ]
    assert len(backup.archives(d)) == 2 and (d / "notes.txt").exists()

    # A failure is reported, not raised.
    broken = keep2.model_copy(update={"database_url": "postgresql://vero@db/vero"})
    for p in backup.archives(d):
        p.unlink()
    assert not backup.run_scheduled(broken, report)
    assert reports[-1][0] == "backup.failed" and "pg_dump" in str(reports[-1][1]["error"])


def test_cli_backup_verify_restore(
    app: FastAPI,
    owner: TestClient,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _make_data(settings)
    monkeypatch.setenv("VERO_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("VERO_BACKUP_KEY", KEY)
    out = tmp_path / "offsite"
    assert cli.main(["backup", "--out", str(out), "--keep", "1"]) == 0
    [archive] = backup.archives(out)
    assert "Backup written" in capsys.readouterr().out

    assert cli.main(["verify", str(archive)]) == 0
    assert "Backup OK" in capsys.readouterr().out

    target = tmp_path / "restored"
    assert cli.main(["restore", str(archive), "--to", str(target)]) == 0
    assert (target / "uploads" / "u1" / "note.txt").read_bytes() == NOTE
    assert _usernames(target / "vero.db") == ["owner"]

    monkeypatch.setenv("VERO_BACKUP_KEY", "the wrong passphrase!")
    assert cli.main(["verify", str(archive)]) == 1
    assert "Wrong backup key" in capsys.readouterr().err
