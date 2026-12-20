"""Command line: `vero` runs the server; `vero backup`, `vero verify` and `vero restore` manage
encrypted backups; `vero doctor` checks the setup and says how to fix it; `vero voicecheck`
tries the voice services and the AI.

The backup passphrase is read from VERO_BACKUP_KEY only, never from an
argument, so it doesn't show in the process list or shell history."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import uvicorn


def serve() -> None:
    """Run the API server (used by `vero` script and the Docker image)."""
    uvicorn.run(
        "vero.main:create_app",
        factory=True,
        host=os.environ.get("VERO_HOST", "127.0.0.1"),
        port=int(os.environ.get("VERO_PORT", "8000")),
        proxy_headers=False,
        server_header=False,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vero", description="Vero, a self-hosted assistant.")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="run the server (the default)")
    b = sub.add_parser("backup", help="write an encrypted backup of the database and files")
    b.add_argument("--out", type=Path, help="folder for the backup (default VERO_BACKUP_DIR)")
    b.add_argument("--keep", type=int, help="then delete all but this many newest backups there")
    v = sub.add_parser("verify", help="decrypt and check a backup without restoring it")
    v.add_argument("archive", type=Path)
    r = sub.add_parser("restore", help="restore a backup into a new or empty folder")
    r.add_argument("archive", type=Path)
    r.add_argument("--to", type=Path, required=True, help="the new data folder")
    d = sub.add_parser("doctor", help="check keys, voice, search and backups, and say what to fix")
    d.add_argument(
        "--live",
        action="store_true",
        help="also try the services: Anthropic, one web search, decrypt the newest backup",
    )
    d.add_argument(
        "--env-file",
        type=Path,
        help="read settings from this .env file too (to check before the first start)",
    )
    c = sub.add_parser("voicecheck", help="try the voice services and the AI, with timings")
    c.add_argument("--model", help="the chat model to try (default VERO_DEFAULT_MODEL)")
    c.add_argument("--name", default="Jordan", help="the name Vero calls you in the test")
    args = parser.parse_args(argv)

    if args.command in (None, "serve"):
        serve()
        return 0
    if args.command == "doctor":
        from vero import doctor

        return doctor.run(live=args.live, env_file=args.env_file)
    if args.command == "voicecheck":
        from vero.voicecheck import run

        return run(args.model, args.name)

    from vero.config import Settings
    from vero.services import backup

    settings = Settings()
    try:
        if args.command == "backup":
            result = backup.backup(settings, args.out)
            print(f"Backup written: {result.path} ({result.size} bytes, {result.files} files)")
            if args.keep:
                for p in backup.prune(result.path.parent, args.keep):
                    print(f"Removed old backup: {p.name}")
        elif args.command == "verify":
            files = backup.verify(settings, args.archive)
            print(f"Backup OK: database and {files} files decrypt and check out.")
        else:
            files = backup.restore(settings, args.archive, args.to)
            print(
                f"Restored the database and {files} files into {args.to.resolve()}. "
                "Point VERO_DATA_DIR there (and keep VERO_SECRET_KEY the same) to use it."
            )
    except backup.BackupError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0
