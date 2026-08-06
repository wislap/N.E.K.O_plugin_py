from __future__ import annotations

import argparse
import gzip
import hashlib
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.parse import quote, unquote, urlparse


def _sqlite_path_from_database_url(database_url: str) -> Path:
    parsed = urlparse(database_url)
    if not parsed.scheme.startswith("sqlite"):
        raise SystemExit("restore_sqlite.py only supports sqlite DATABASE_URL values")
    if parsed.path in {"", "/"}:
        raise SystemExit(f"cannot resolve sqlite database path from {database_url!r}")
    # SQLAlchemy absolute SQLite URLs use four slashes, e.g.
    # sqlite+aiosqlite:////data/plugin_market.db. urlparse keeps the leading
    # double slash in path, but sqlite3 URI mode treats //data as an authority.
    path = unquote(parsed.path)
    if parsed.netloc == "" and path.startswith("//"):
        path = path[1:]
    return Path(path)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_backup_checksum(backup: Path) -> None:
    if backup.suffix != ".gz":
        return

    checksum_path = backup.with_suffix(backup.suffix + ".sha256")
    if not checksum_path.is_file():
        raise SystemExit(f"backup checksum file not found: {checksum_path}")

    fields = checksum_path.read_text(encoding="utf-8").split()
    if len(fields) != 2 or fields[1] != backup.name:
        raise SystemExit(f"invalid backup checksum file: {checksum_path}")
    expected = fields[0].lower()
    if len(expected) != 64 or any(
        character not in "0123456789abcdef" for character in expected
    ):
        raise SystemExit(f"invalid SHA-256 in backup checksum file: {checksum_path}")

    actual = _sha256(backup)
    if actual != expected:
        raise SystemExit(f"backup SHA-256 mismatch: expected {expected}, got {actual}")


def _readonly_sqlite_uri(path: Path) -> str:
    return f"file:{quote(str(path.resolve()))}?mode=ro&immutable=1"


def _verify_sqlite_image(database: Path) -> None:
    try:
        with closing(
            sqlite3.connect(_readonly_sqlite_uri(database), uri=True)
        ) as connection:
            result = connection.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.DatabaseError as error:
        raise SystemExit(f"restored SQLite image is invalid: {error}") from error
    if result != [("ok",)]:
        details = "; ".join(str(row[0]) for row in result)
        raise SystemExit(f"restored SQLite image failed integrity_check: {details}")


def _fsync_file(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def _fsync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _checkpoint_existing_target(target: Path) -> None:
    if not target.exists():
        removed_sidecar = False
        for suffix in ("-wal", "-shm"):
            sidecar = Path(f"{target}{suffix}")
            if sidecar.exists():
                sidecar.unlink()
                removed_sidecar = True
        if removed_sidecar:
            _fsync_directory(target.parent)
        return

    try:
        with closing(sqlite3.connect(target)) as connection:
            checkpoint = connection.execute(
                "PRAGMA wal_checkpoint(TRUNCATE)"
            ).fetchone()
    except sqlite3.DatabaseError as error:
        raise SystemExit(
            f"cannot checkpoint existing target database: {error}"
        ) from error
    if checkpoint is None or checkpoint[0] != 0:
        raise SystemExit(
            "cannot checkpoint existing target database: database is busy; stop the app"
        )

    _fsync_file(target)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{target}{suffix}")
        if sidecar.exists():
            sidecar.unlink()
    _fsync_directory(target.parent)


def restore_sqlite(backup: Path, target: Path, force: bool = False) -> None:
    if not backup.exists():
        raise SystemExit(f"backup file not found: {backup}")
    if target.exists() and not force:
        raise SystemExit(
            f"target already exists: {target}. Stop the app and pass --force to overwrite."
        )

    _verify_backup_checksum(backup)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".restore-tmp",
        delete=False,
    ) as temporary:
        tmp_target = Path(temporary.name)
    try:
        if backup.suffix == ".gz":
            with gzip.open(backup, "rb") as src, tmp_target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
        else:
            shutil.copy2(backup, tmp_target)

        _verify_sqlite_image(tmp_target)
        _fsync_file(tmp_target)

        # Once the stopped application's WAL is folded into the old main DB,
        # either side of the final rename is a complete, startable snapshot.
        _checkpoint_existing_target(target)
        tmp_target.replace(target)
        _fsync_directory(target.parent)
    finally:
        if tmp_target.exists():
            tmp_target.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Restore a SQLite backup. Stop backend before running."
    )
    parser.add_argument("backup", type=Path, help="Backup .db or .db.gz path")
    parser.add_argument(
        "--database",
        type=Path,
        default=None,
        help="SQLite database path. Defaults to DATABASE_URL.",
    )
    parser.add_argument("--force", action="store_true", help="Overwrite target DB")
    args = parser.parse_args()

    target = args.database
    if target is None:
        target = _sqlite_path_from_database_url(os.environ.get("DATABASE_URL", ""))

    restore_sqlite(args.backup, target, force=args.force)
    print(f"restored {args.backup} -> {target}")


if __name__ == "__main__":
    main()
