from __future__ import annotations

import argparse
import fcntl
import gzip
import hashlib
import os
import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlparse


def _sqlite_path_from_database_url(database_url: str) -> Path:
    parsed = urlparse(database_url)
    if not parsed.scheme.startswith("sqlite"):
        raise SystemExit("backup_sqlite.py only supports sqlite DATABASE_URL values")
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


def _readonly_sqlite_uri(path: Path) -> str:
    resolved = path.resolve()
    return f"file:{quote(str(resolved))}?mode=ro"


@contextmanager
def _timestamp_lock(output_dir: Path, stamp: str) -> Iterator[None]:
    lock_key = hashlib.sha256(
        f"{output_dir.resolve()}\0{stamp}".encode()
    ).hexdigest()[:24]
    lock_path = Path(tempfile.gettempdir()) / f"neko-sqlite-backup-{lock_key}.lock"
    with lock_path.open("a+b") as lock_handle:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        yield


def _verified_archive_exists(archive: Path) -> bool:
    checksum_path = archive.with_suffix(archive.suffix + ".sha256")
    if not archive.is_file() or not checksum_path.is_file():
        return False
    try:
        fields = checksum_path.read_text(encoding="utf-8").split()
        return (
            len(fields) == 2
            and fields[1] == archive.name
            and fields[0] == _sha256(archive)
        )
    except OSError:
        return False


def _backup_sqlite_claim(
    source: Path,
    output_dir: Path,
    keep_plain: bool = False,
) -> tuple[Path, str]:
    if not source.exists():
        raise SystemExit(f"database file not found: {source}")

    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    plain_tmp = output_dir / f"plugin_market-{stamp}.db.tmp"
    plain_final = output_dir / f"plugin_market-{stamp}.db"
    gz_tmp = output_dir / f"plugin_market-{stamp}.db.gz.tmp"
    gz_final = output_dir / f"plugin_market-{stamp}.db.gz"

    with _timestamp_lock(output_dir, stamp):
        if _verified_archive_exists(gz_final):
            if not keep_plain:
                plain_final.unlink(missing_ok=True)
                return gz_final, "reused"
            if plain_final.is_file():
                return gz_final, "reused"

        plain_tmp.unlink(missing_ok=True)
        gz_tmp.unlink(missing_ok=True)

        src_conn = sqlite3.connect(_readonly_sqlite_uri(source), uri=True)
        dst_conn = sqlite3.connect(plain_tmp)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        plain_tmp.replace(plain_final)

        with plain_final.open("rb") as raw, gzip.open(
            gz_tmp, "wb", compresslevel=9
        ) as zipped:
            shutil.copyfileobj(raw, zipped)
        gz_tmp.replace(gz_final)

        checksum = _sha256(gz_final)
        (gz_final.with_suffix(gz_final.suffix + ".sha256")).write_text(
            f"{checksum}  {gz_final.name}\n",
            encoding="utf-8",
        )

        if not keep_plain:
            plain_final.unlink()

        return gz_final, "written"


def backup_sqlite(source: Path, output_dir: Path, keep_plain: bool = False) -> Path:
    backup_path, _claim = _backup_sqlite_claim(
        source,
        output_dir,
        keep_plain=keep_plain,
    )
    return backup_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Create an online SQLite backup.")
    parser.add_argument(
        "--database",
        type=Path,
        default=None,
        help="SQLite database path. Defaults to DATABASE_URL.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("/backups"),
        help="Directory where backup files are written.",
    )
    parser.add_argument(
        "--keep-plain",
        action="store_true",
        help="Keep the intermediate .db backup next to the compressed copy.",
    )
    args = parser.parse_args()

    source = args.database
    if source is None:
        source = _sqlite_path_from_database_url(os.environ.get("DATABASE_URL", ""))

    backup_path, claim = _backup_sqlite_claim(
        source,
        args.output_dir,
        keep_plain=args.keep_plain,
    )
    print(f"backup {claim}: {backup_path}")


if __name__ == "__main__":
    main()
