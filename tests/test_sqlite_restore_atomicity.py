from __future__ import annotations

from dataclasses import dataclass
import gzip
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from tests.sqlite_process_helpers import REPOSITORY


@dataclass(frozen=True)
class RestoreResult:
    returncode: int
    stdout: str
    stderr: str


class RestoreAcceptedInvalidSqlite(AssertionError):
    """A corrupt SQLite image replaced a healthy target as a successful restore."""


def _run_restore(backup: Path, target: Path) -> RestoreResult:
    completed = subprocess.run(
        [
            sys.executable,
            "scripts/restore_sqlite.py",
            str(backup),
            "--database",
            str(target),
            "--force",
        ],
        cwd=REPOSITORY,
        env={**os.environ, "ENVIRONMENT": "development"},
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return RestoreResult(completed.returncode, completed.stdout, completed.stderr)


def _create_marker_database(database: Path, marker: str) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE restore_atomicity_fixture (marker TEXT NOT NULL UNIQUE)"
        )
        connection.execute(
            "INSERT INTO restore_atomicity_fixture(marker) VALUES (?)", (marker,)
        )
        connection.commit()


def _create_backup(source: Path, output_directory: Path) -> Path:
    completed = subprocess.run(
        [
            sys.executable,
            "scripts/backup_sqlite.py",
            "--database",
            str(source),
            "--output-dir",
            str(output_directory),
        ],
        cwd=REPOSITORY,
        env={**os.environ, "ENVIRONMENT": "development"},
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    backups = list(output_directory.glob("*.db.gz"))
    assert len(backups) == 1, completed.stdout
    return backups[0]


def _install_authentic_stale_sidecars(database: Path) -> dict[str, bytes]:
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute(
            "CREATE TABLE stale_wal_fixture (payload BLOB NOT NULL)"
        )
        connection.execute(
            "INSERT INTO stale_wal_fixture(payload) VALUES (zeroblob(65536))"
        )
        connection.commit()
        captured = {
            suffix: Path(f"{database}{suffix}").read_bytes()
            for suffix in ("-wal", "-shm")
        }

    # SQLite normally removes its sidecars after the last clean close. Reinstall
    # the bytes captured from the real WAL session to model files left behind by
    # a terminated previous server, without keeping a writer alive during restore.
    for suffix, contents in captured.items():
        Path(f"{database}{suffix}").write_bytes(contents)
    return captured


def _read_marker(database: Path) -> str:
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        return connection.execute(
            "SELECT marker FROM restore_atomicity_fixture"
        ).fetchone()[0]


def test_force_restore_replaces_existing_database_and_removes_stale_sidecars(
    tmp_path: Path,
) -> None:
    source = tmp_path / "replacement.sqlite3"
    target = tmp_path / "existing.sqlite3"
    backup_directory = tmp_path / "backups"
    _create_marker_database(source, "replacement-snapshot")
    _create_marker_database(target, "existing-snapshot")
    backup = _create_backup(source, backup_directory)
    with gzip.open(backup, "rb") as compressed:
        expected_database = compressed.read()
    _install_authentic_stale_sidecars(target)

    result = _run_restore(backup, target)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"restored {backup} -> {target}"
    # Compare bytes before any SQLite connection can create or consume sidecars.
    assert target.read_bytes() == expected_database
    assert not Path(f"{target}-wal").exists()
    assert not Path(f"{target}-shm").exists()
    with sqlite3.connect(target) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        markers = connection.execute(
            "SELECT marker FROM restore_atomicity_fixture ORDER BY marker"
        ).fetchall()
        stale_table = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table' AND name = 'stale_wal_fixture'
            """
        ).fetchone()
    assert markers == [("replacement-snapshot",)]
    assert stale_table is None


@pytest.mark.parametrize(
    ("damage", "expected_error"),
    [
        (
            "truncated",
            "EOFError: Compressed file ended before the end-of-stream marker",
        ),
        ("invalid_trailer", "gzip.BadGzipFile: Incorrect length of data produced"),
    ],
)
def test_failed_gzip_restore_preserves_existing_database_and_sidecars(
    tmp_path: Path,
    damage: str,
    expected_error: str,
) -> None:
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "existing.sqlite3"
    backup_directory = tmp_path / "backups"
    _create_marker_database(source, "unreachable-replacement")
    _create_marker_database(target, "preserved-existing-snapshot")
    backup = _create_backup(source, backup_directory)
    archive = backup.read_bytes()
    if damage == "truncated":
        backup.write_bytes(archive[:-8])
    else:
        backup.write_bytes(archive[:-1] + bytes([archive[-1] ^ 0xFF]))

    sidecars = _install_authentic_stale_sidecars(target)
    target_before = target.read_bytes()

    result = _run_restore(backup, target)

    assert result.returncode != 0
    assert "restored" not in result.stdout
    assert expected_error in result.stderr
    assert target.read_bytes() == target_before
    for suffix, contents in sidecars.items():
        assert Path(f"{target}{suffix}").read_bytes() == contents
    assert _read_marker(target) == "preserved-existing-snapshot"


@pytest.mark.xfail(
    strict=True,
    raises=RestoreAcceptedInvalidSqlite,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#46: restore_sqlite.py replaces "
        "a healthy database before validating the restored SQLite image"
    ),
)
def test_restore_rejects_checksum_matching_archive_with_invalid_sqlite(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "existing.sqlite3"
    backup_directory = tmp_path / "backups"
    _create_marker_database(source, "source-snapshot")
    _create_marker_database(target, "preserved-existing-snapshot")
    backup = _create_backup(source, backup_directory)

    with gzip.open(backup, "rb") as compressed:
        valid_database = compressed.read()
    assert len(valid_database) > 4096
    invalid_database = valid_database[:4096]
    invalid_fixture = tmp_path / "independently-invalid.sqlite3"
    invalid_fixture.write_bytes(invalid_database)
    with sqlite3.connect(invalid_fixture) as connection:
        with pytest.raises(sqlite3.DatabaseError, match="malformed"):
            connection.execute("PRAGMA integrity_check").fetchall()
    with gzip.open(backup, "wb") as compressed:
        compressed.write(invalid_database)
    checksum = hashlib.sha256(backup.read_bytes()).hexdigest()
    backup.with_suffix(backup.suffix + ".sha256").write_text(
        f"{checksum}  {backup.name}\n",
        encoding="utf-8",
    )

    sidecars = _install_authentic_stale_sidecars(target)
    target_before = target.read_bytes()

    result = _run_restore(backup, target)

    accepted_invalid_archive = (
        result.returncode == 0
        and result.stdout.strip() == f"restored {backup} -> {target}"
        and result.stderr == ""
        and target.read_bytes() == invalid_database
        and not Path(f"{target}-wal").exists()
        and not Path(f"{target}-shm").exists()
    )
    if accepted_invalid_archive:
        raise RestoreAcceptedInvalidSqlite(
            "restore accepted a fully decompressible, checksum-matching archive "
            "whose SQLite image independently fails PRAGMA integrity_check"
        )

    assert result.returncode != 0, result.stderr
    assert "restored" not in result.stdout
    assert target.read_bytes() == target_before
    for suffix, contents in sidecars.items():
        assert Path(f"{target}{suffix}").read_bytes() == contents
