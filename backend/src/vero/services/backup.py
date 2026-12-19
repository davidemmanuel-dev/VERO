"""Encrypted backups of the database and the data directory, and a checked restore.

An archive is a tar stream encrypted in 1 MiB chunks with AES-256-GCM:

    header  = MAGIC (8) | salt (16) | nonce prefix (4)
    record  = final flag (1) | length (4) | ciphertext + tag

The key comes from VERO_BACKUP_KEY through scrypt with the archive's own salt. Each chunk's
nonce is the prefix plus the chunk number, and the header and final flag are authenticated
with it, so reordered, swapped, cut-short or edited archives are refused. Nothing is ever
written unencrypted: with no key set, backups are off.

The archive holds `manifest.json`, `db/vero.db` (a consistent copy made with SQLite's
online backup) and `files/...`, every other file in the data directory (uploads, workspace,
settings, skills, secret.key when the key lives there) except the backups themselves.
Restore writes into a new or empty directory only, accepts only plain files and folders
inside it, and removes what it wrote if anything fails. The result is a ready data
directory.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import IO, Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from vero.config import Settings

log = logging.getLogger("vero.backup")

MAGIC = b"VEROBAK1"
CHUNK = 1 << 20
FORMAT = 1
SUFFIX = ".vbak"
NAME = re.compile(r"^vero-backup-\d{8}-\d{6}(-\d+)?\.vbak$")
_DB_NAMES = ("vero.db", "vero.db-wal", "vero.db-shm", "vero.db-journal")


class BackupError(RuntimeError):
    """A backup could not be made, or an archive could not be read or restored."""


@dataclass(frozen=True)
class BackupResult:
    path: Path
    size: int
    files: int


def _key(settings: Settings) -> bytes:
    if settings.backup_key is None:
        raise BackupError("Backups are off: set VERO_BACKUP_KEY (16+ characters) to turn them on.")
    return settings.backup_key.get_secret_value().encode()


def _derive(passphrase: bytes, salt: bytes) -> AESGCM:
    return AESGCM(Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase))


def _nonce(prefix: bytes, n: int) -> bytes:
    return prefix + n.to_bytes(8, "big")


class _Encrypt(io.RawIOBase):
    """A write-only stream that encrypts what tarfile writes into it."""

    def __init__(self, out: IO[bytes], passphrase: bytes) -> None:
        salt, prefix = os.urandom(16), os.urandom(4)
        self._header = MAGIC + salt + prefix
        self._prefix = prefix
        self._aead = _derive(passphrase, salt)
        self._out = out
        self._buf = bytearray()
        self._n = 0
        out.write(self._header)

    def writable(self) -> bool:
        return True

    def write(self, b: Any) -> int:
        self._buf += b
        while len(self._buf) > CHUNK:
            self._emit(bytes(self._buf[:CHUNK]), final=False)
            del self._buf[:CHUNK]
        return len(b)

    def _emit(self, data: bytes, final: bool) -> None:
        flag = b"\x01" if final else b"\x00"
        ct = self._aead.encrypt(_nonce(self._prefix, self._n), data, self._header + flag)
        self._out.write(flag + len(ct).to_bytes(4, "big") + ct)
        self._n += 1

    def finish(self) -> None:
        self._emit(bytes(self._buf), final=True)
        self._buf.clear()


class _Decrypt(io.RawIOBase):
    """A read-only stream of the plaintext; raises BackupError on any tampering."""

    def __init__(self, src: IO[bytes], passphrase: bytes) -> None:
        header = src.read(len(MAGIC) + 20)
        if len(header) != len(MAGIC) + 20 or not header.startswith(MAGIC):
            raise BackupError("Not a Vero backup, or from an unknown version.")
        self._header = header
        self._prefix = header[-4:]
        self._aead = _derive(passphrase, header[len(MAGIC) : len(MAGIC) + 16])
        self._src = src
        self._buf = b""
        self._n = 0
        self._done = False

    def readable(self) -> bool:
        return True

    def _next(self) -> None:
        head = self._src.read(5)
        if len(head) != 5:
            raise BackupError("The backup is cut short.")
        flag, size = head[:1], int.from_bytes(head[1:], "big")
        if flag not in (b"\x00", b"\x01") or size > CHUNK + 16:
            raise BackupError("The backup is damaged.")
        ct = self._src.read(size)
        if len(ct) != size:
            raise BackupError("The backup is cut short.")
        try:
            self._buf = self._aead.decrypt(_nonce(self._prefix, self._n), ct, self._header + flag)
        except InvalidTag as exc:
            raise BackupError("Wrong backup key, or the backup was changed.") from exc
        self._n += 1
        if flag == b"\x01":
            self._done = True
            if self._src.read(1):
                raise BackupError("The backup has data after its end.")

    def readinto(self, b: Any) -> int:
        while not self._buf and not self._done:
            self._next()
        n = min(len(b), len(self._buf))
        b[:n] = self._buf[:n]
        self._buf = self._buf[n:]
        return n


def _sqlite_path(settings: Settings) -> Path:
    url = settings.resolved_database_url
    if not url.startswith("sqlite:///"):
        raise BackupError(
            "Vero backs up its built-in SQLite database only. For PostgreSQL use pg_dump, "
            "and back up the data directory with this command."
        )
    return Path(url.removeprefix("sqlite:///")).resolve()


def _data_files(settings: Settings, db_path: Path) -> Iterator[tuple[Path, str]]:
    root = settings.data_dir.resolve()
    skip = {settings.resolved_backup_dir}
    if db_path.parent == root:
        skip |= {root / n for n in _DB_NAMES}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = sorted(
            d for d in dirnames if (here / d) not in skip and not (here / d).is_symlink()
        )
        for name in sorted(filenames):
            p = here / name
            if p in skip or p.is_symlink() or not p.is_file() or name.endswith(".partial"):
                continue
            yield p, p.relative_to(root).as_posix()


def _add_bytes(tar: tarfile.TarFile, name: str, data: bytes, when: float) -> None:
    info = tarfile.TarInfo(name)
    info.size, info.mtime, info.mode = len(data), int(when), 0o600
    tar.addfile(info, io.BytesIO(data))


def _write_private(path: Path) -> IO[bytes]:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    return os.fdopen(fd, "wb")


def backup(settings: Settings, out_dir: Path | None = None) -> BackupResult:
    """Write one encrypted archive into out_dir (default the backup directory)."""
    passphrase = _key(settings)
    db_path = _sqlite_path(settings)
    if not db_path.is_file():
        raise BackupError(f"No database at {db_path}.")
    out_dir = (out_dir or settings.resolved_backup_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    stem = f"vero-backup-{now:%Y%m%d-%H%M%S}"
    final = out_dir / f"{stem}{SUFFIX}"
    i = 1
    while final.exists():
        final = out_dir / f"{stem}-{i}{SUFFIX}"
        i += 1
    partial = final.with_name(final.name + ".partial")
    fd, snap_name = tempfile.mkstemp(prefix="vero-snap-", suffix=".db", dir=out_dir)
    os.close(fd)
    snap = Path(snap_name)
    files = 0
    try:
        src = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
        dst = sqlite3.connect(snap)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        with _write_private(partial) as raw:
            enc = _Encrypt(raw, passphrase)
            with tarfile.open(fileobj=enc, mode="w|", format=tarfile.PAX_FORMAT) as tar:
                manifest = {"format": FORMAT, "created_at": now.isoformat(), "app": "vero"}
                _add_bytes(tar, "manifest.json", json.dumps(manifest).encode(), now.timestamp())
                tar.add(snap, arcname="db/vero.db", recursive=False)
                for path, rel in _data_files(settings, db_path):
                    if path == snap:
                        continue
                    tar.add(path, arcname=f"files/{rel}", recursive=False)
                    files += 1
            enc.finish()
            raw.flush()
            os.fsync(raw.fileno())
        partial.replace(final)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    finally:
        snap.unlink(missing_ok=True)
    return BackupResult(final, final.stat().st_size, files)


def _safe_name(name: str) -> PurePosixPath:
    p = PurePosixPath(name)
    if (
        not name
        or "\\" in name
        or "\x00" in name
        or ":" in name
        or p.is_absolute()
        or re.match(r"^[A-Za-z]:", name)
        or any(part in ("", ".", "..") for part in p.parts)
    ):
        raise BackupError(f"The backup holds an unsafe path: {name!r}")
    return p


def _restore_stream(src: IO[bytes], passphrase: bytes, target: Path) -> int:
    """Write every member into target; return the number of data files."""
    files = 0
    seen_db = False
    stream = io.BufferedReader(_Decrypt(src, passphrase), buffer_size=CHUNK)
    try:
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            members = iter(tar)
            first = next(members, None)
            if first is None or first.name != "manifest.json" or not first.isfile():
                raise BackupError("The backup has no manifest.")
            fh = tar.extractfile(first)
            try:
                manifest = json.loads(fh.read(65536)) if fh else None
            except ValueError:
                manifest = None
            if (
                not isinstance(manifest, dict)
                or manifest.get("format") != FORMAT
                or manifest.get("app") != "vero"
            ):
                raise BackupError("The backup is from an unknown version.")
            for m in members:
                name = _safe_name(m.name)
                if not m.isfile():
                    raise BackupError(f"The backup holds something other than a file: {m.name!r}")
                if name == PurePosixPath("db/vero.db"):
                    rel, seen_db = PurePosixPath("vero.db"), True
                elif name.parts[0] == "files" and len(name.parts) > 1:
                    rel = PurePosixPath(*name.parts[1:])
                    if rel.name in _DB_NAMES and len(rel.parts) == 1:
                        raise BackupError(f"The backup holds a second database: {m.name!r}")
                    files += 1
                else:
                    raise BackupError(f"The backup holds an unexpected entry: {m.name!r}")
                data = tar.extractfile(m)
                if data is None:
                    raise BackupError(f"The backup entry can't be read: {m.name!r}")
                dest = target.joinpath(*rel.parts)
                if not dest.resolve().is_relative_to(target):
                    raise BackupError(f"The backup holds an unsafe path: {m.name!r}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with _write_private(dest) as f:
                    shutil.copyfileobj(data, f, CHUNK)
    except tarfile.TarError as exc:
        raise BackupError("The backup is damaged.") from exc
    except FileExistsError as exc:
        raise BackupError("The backup holds the same file twice.") from exc
    if not seen_db:
        raise BackupError("The backup has no database.")
    return files


def verify(settings: Settings, archive: Path) -> int:
    """Restore an archive into a temporary folder, check it, and delete it again: the
    same steps as a real restore. Returns its file count."""
    _key(settings)
    with tempfile.TemporaryDirectory(prefix="vero-verify-") as tmp:
        return restore(settings, archive, Path(tmp) / "data")


def restore(settings: Settings, archive: Path, target: Path) -> int:
    """Restore an archive into a new or empty directory; on any failure, leave it empty."""
    passphrase = _key(settings)
    target = target.resolve()
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise BackupError(f"{target} is not empty. Restore into a new or empty folder.")
    created = not target.exists()
    target.mkdir(parents=True, exist_ok=True)
    try:
        with archive.open("rb") as src:
            files = _restore_stream(src, passphrase, target)
        with closing(sqlite3.connect(target / "vero.db")) as con:
            ok = con.execute("PRAGMA integrity_check").fetchone()
        if not ok or ok[0] != "ok":
            raise BackupError("The restored database failed its integrity check.")
    except BaseException:
        if created:
            shutil.rmtree(target, ignore_errors=True)
        else:
            for child in target.iterdir():
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
        raise
    return files


def archives(directory: Path) -> list[Path]:
    """Backups in a directory, oldest first."""
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.iterdir() if NAME.match(p.name) and p.is_file())


def prune(directory: Path, keep: int) -> list[Path]:
    """Delete all but the newest `keep` backups. Returns what was deleted."""
    old = archives(directory)[:-keep] if keep > 0 else []
    for p in old:
        p.unlink(missing_ok=True)
    return old


def due(settings: Settings, now: datetime | None = None) -> bool:
    if settings.backup_key is None or settings.backup_interval_hours == 0:
        return False
    found = archives(settings.resolved_backup_dir)
    if not found:
        return True
    last = datetime.fromtimestamp(found[-1].stat().st_mtime, UTC)
    return (now or datetime.now(UTC)) - last >= timedelta(hours=settings.backup_interval_hours)


def run_scheduled(settings: Settings, report: Callable[[str, dict[str, object]], None]) -> bool:
    """Make a backup if one is due, prune old ones, and report the outcome."""
    if not due(settings):
        return False
    try:
        result = backup(settings)
    except Exception as exc:
        log.exception("Scheduled backup failed")
        report("backup.failed", {"error": str(exc)[:300]})
        return False
    removed = prune(settings.resolved_backup_dir, settings.backup_keep)
    report(
        "backup.created",
        {
            "file": result.path.name,
            "bytes": result.size,
            "files": result.files,
            "pruned": len(removed),
        },
    )
    return True


async def loop(settings: Settings, report: Callable[[str, dict[str, object]], None]) -> None:
    """Check every 15 minutes whether a backup is due."""
    while True:
        try:
            await asyncio.to_thread(run_scheduled, settings, report)
        except Exception:
            log.exception("Backup check failed")
        await asyncio.sleep(900)
