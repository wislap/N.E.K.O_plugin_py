"""Copy a verified SQLite backup into an empty PostgreSQL database."""
from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import os
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy.engine import URL, make_url

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.postgresql_data_migration import migrate_sqlite_to_postgresql


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_source_backup(backup: Path) -> None:
    if not backup.is_file() or backup.suffix != ".gz":
        raise SystemExit("source backup must be an existing .db.gz file")
    checksum_path = backup.with_suffix(backup.suffix + ".sha256")
    if not checksum_path.is_file():
        raise SystemExit(f"source checksum file not found: {checksum_path}")
    fields = checksum_path.read_text(encoding="utf-8").split()
    if len(fields) != 2 or fields[1] != backup.name:
        raise SystemExit(f"invalid source checksum file: {checksum_path}")
    expected = fields[0].lower()
    if len(expected) != 64 or any(
        character not in "0123456789abcdef" for character in expected
    ):
        raise SystemExit(f"invalid source SHA-256: {checksum_path}")
    actual = _sha256(backup)
    if actual != expected:
        raise SystemExit(
            f"source backup SHA-256 mismatch: expected {expected}, got {actual}"
        )


@contextmanager
def _extracted_source_backup(backup: Path) -> Iterator[Path]:
    _verify_source_backup(backup)
    with tempfile.TemporaryDirectory(prefix="neko-market-pg-migration-") as directory:
        database = Path(directory) / "source.db"
        try:
            with gzip.open(backup, "rb") as source, database.open("wb") as target:
                shutil.copyfileobj(source, target)
        except (OSError, gzip.BadGzipFile) as error:
            raise SystemExit(f"cannot extract source backup: {error}") from error
        yield database


def _write_report(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".partial",
        delete=False,
    ) as temporary:
        temporary_path = Path(temporary.name)
        json.dump(payload, temporary, ensure_ascii=False, indent=2, sort_keys=True)
        temporary.write("\n")
        temporary.flush()
        os.fsync(temporary.fileno())
    try:
        temporary_path.replace(path)
        directory_descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    finally:
        temporary_path.unlink(missing_ok=True)


async def _run(args: argparse.Namespace) -> None:
    target_database_url = args.target_database_url_file.read_text(
        encoding="utf-8"
    ).strip()
    if not target_database_url:
        raise SystemExit("target database URL file is empty")
    parsed_target = make_url(target_database_url)
    if (
        args.expected_target_host
        and parsed_target.host != args.expected_target_host
    ):
        raise SystemExit(
            f"target host is {parsed_target.host!r}, "
            f"expected {args.expected_target_host!r}"
        )
    if args.mode == "rehearsal":
        if args.expected_target_database != "neko_market_rehearsal":
            raise SystemExit(
                "rehearsal target database must be neko_market_rehearsal"
            )
        if not args.expected_target_host:
            raise SystemExit("rehearsal requires --expected-target-host")
    writers_stopped = args.confirm_writers_stopped or (
        os.environ.get("MARKET_CONFIRM_WRITERS_STOPPED", "").lower() == "true"
    )
    if args.mode == "cutover" and not writers_stopped:
        raise SystemExit("cutover requires --confirm-writers-stopped")

    with _extracted_source_backup(args.source_backup) as source_database:
        source_database_url = URL.create(
            "sqlite+aiosqlite", database=str(source_database)
        ).render_as_string(hide_password=False)
        report = await migrate_sqlite_to_postgresql(
            source_database_url=source_database_url,
            target_database_url=target_database_url,
            expected_target_database=args.expected_target_database,
            writers_stopped=writers_stopped or args.mode == "rehearsal",
            batch_size=args.batch_size,
        )

    payload = report.to_dict()
    payload.pop("source_database", None)
    payload.update(
        {
            "mode": args.mode,
            "source_backup": args.source_backup.name,
            "verified": all(table.matches for table in report.tables),
        }
    )
    _write_report(args.report, payload)
    print(
        f"migration {report.claim} and verified: {report.total_rows} rows across "
        f"{len(report.tables)} tables; report={args.report}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Migrate a verified SQLite backup into empty PostgreSQL."
    )
    parser.add_argument("--source-backup", required=True, type=Path)
    parser.add_argument("--target-database-url-file", required=True, type=Path)
    parser.add_argument("--expected-target-database", required=True)
    parser.add_argument("--expected-target-host")
    parser.add_argument("--mode", required=True, choices=("rehearsal", "cutover"))
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--confirm-writers-stopped", action="store_true")
    args = parser.parse_args()
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
