from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import pytest

from app.services.readiness_service import expected_migration_heads
from tests.sqlite_process_helpers import REPOSITORY, migrate_to_head


_START_WRAPPER = """
from datetime import UTC, datetime as real_datetime
from pathlib import Path
import sys
import time

ready = Path(sys.argv[1])
gate = Path(sys.argv[2])
arguments = sys.argv[3:]
ready.touch()
deadline = time.monotonic() + 10
while not gate.exists():
    if time.monotonic() >= deadline:
        raise SystemExit("start gate was not released within 10 seconds")
    time.sleep(0.001)

import scripts.backup_sqlite as backup_sqlite

class FrozenDateTime:
    @classmethod
    def now(cls, timezone):
        assert timezone is UTC
        return real_datetime(2026, 8, 6, 12, 34, 56, tzinfo=UTC)

backup_sqlite.datetime = FrozenDateTime
sys.argv = ["backup_sqlite.py", *arguments]
backup_sqlite.main()
"""

EXPECTED_ARTIFACT_NAME = "plugin_market-20260806-123456.db.gz"
EXPECTED_COLLISION_ERROR = (
    "sqlite3.OperationalError: attempt to write a readonly database"
)


@dataclass(frozen=True)
class BackupResult:
    returncode: int
    stdout: str
    stderr: str
    claim: str | None
    artifact: Path | None


class ConcurrentBackupCollision(AssertionError):
    """The two valid backup requests interfered through shared output paths."""


def _add_large_compressible_fixture(database: Path) -> None:
    """Stretch both real backup processes without changing product tables."""
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            CREATE TABLE backup_cli_concurrency_fixture (
                marker TEXT NOT NULL UNIQUE,
                payload BLOB NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO backup_cli_concurrency_fixture(marker, payload)
            VALUES (?, zeroblob(?))
            """,
            ("concurrent-backup-snapshot", 256 * 1024 * 1024),
        )
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def _start_gated_backup(
    *,
    database: Path,
    output_directory: Path,
    ready: Path,
    gate: Path,
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            _START_WRAPPER,
            str(ready),
            str(gate),
            "--database",
            str(database),
            "--output-dir",
            str(output_directory),
        ],
        cwd=REPOSITORY,
        env={**os.environ, "ENVIRONMENT": "development"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _wait_for_files(paths: list[Path], processes: list[subprocess.Popen[str]]) -> None:
    deadline = time.monotonic() + 10
    while not all(path.exists() for path in paths):
        exited = [process.returncode for process in processes if process.poll() is not None]
        assert not exited, f"backup launcher exited before the start gate: {exited}"
        assert time.monotonic() < deadline, "backup launchers were not ready within 10 seconds"
        time.sleep(0.002)


def _release_gate(gate: Path) -> None:
    gate.touch()


def _collect_backup(process: subprocess.Popen[str]) -> BackupResult:
    stdout, stderr = process.communicate(timeout=45)
    claims = [
        (claim, Path(line.removeprefix(prefix)))
        for line in stdout.splitlines()
        for claim, prefix in (
            ("written", "backup written: "),
            ("reused", "backup reused: "),
        )
        if line.startswith(prefix)
    ]
    assert len(claims) <= 1, f"one backup invocation made multiple claims: {stdout!r}"
    claim, artifact = claims[0] if claims else (None, None)
    return BackupResult(process.returncode, stdout, stderr, claim, artifact)


def _restore_and_verify_claim(
    result: BackupResult,
    *,
    restore_target: Path,
) -> None:
    assert result.returncode == 0
    assert result.artifact is not None, (
        f"successful backup did not identify its artifact: {result.stdout!r}"
    )
    assert result.claim in {"written", "reused"}

    artifact = result.artifact
    checksum_file = artifact.with_suffix(artifact.suffix + ".sha256")
    assert artifact.is_file()
    assert checksum_file.is_file()
    checksum_fields = checksum_file.read_text(encoding="utf-8").split()
    assert checksum_fields == [hashlib.sha256(artifact.read_bytes()).hexdigest(), artifact.name]

    restored = subprocess.run(
        [
            sys.executable,
            "scripts/restore_sqlite.py",
            str(artifact),
            "--database",
            str(restore_target),
        ],
        cwd=REPOSITORY,
        env={**os.environ, "ENVIRONMENT": "development"},
        check=False,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert restored.returncode == 0, restored.stderr
    assert f"restored {artifact} -> {restore_target}" in restored.stdout

    with sqlite3.connect(restore_target) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        revisions = {
            row[0]
            for row in connection.execute("SELECT version_num FROM alembic_version")
        }
        fixture = connection.execute(
            """
            SELECT marker, length(payload)
            FROM backup_cli_concurrency_fixture
            """
        ).fetchone()
    assert revisions == expected_migration_heads()
    assert fixture == ("concurrent-backup-snapshot", 256 * 1024 * 1024)


@pytest.mark.xfail(
    strict=True,
    raises=ConcurrentBackupCollision,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#45: concurrent backup_sqlite.py "
        "processes share second-resolution temporary and final paths"
    ),
)
def test_concurrent_backup_clis_produce_independently_restorable_claims(
    tmp_path: Path,
) -> None:
    """Every successful CLI claim must own an intact, unambiguous snapshot.

    Two simultaneous requests may either create distinct artifacts or deliberately
    deduplicate: in the latter case exactly one CLI says ``backup written`` and the
    other says ``backup reused``. Two ``backup written`` claims for one overwritten
    path are not deduplication, and an invocation crashing on shared temporary state
    is not an operationally valid outcome.
    """
    database = tmp_path / "concurrent-backup-source.sqlite3"
    output_directory = tmp_path / "backups"
    gate = tmp_path / "start-gate"
    ready_files = [tmp_path / f"backup-{index}.ready" for index in range(2)]
    migrate_to_head(database)
    _add_large_compressible_fixture(database)

    processes = [
        _start_gated_backup(
            database=database,
            output_directory=output_directory,
            ready=ready_files[index],
            gate=gate,
        )
        for index in range(2)
    ]
    results: list[BackupResult] = []
    try:
        _wait_for_files(ready_files, processes)
        _release_gate(gate)
        results = [_collect_backup(process) for process in processes]
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
        for process in processes:
            if process.poll() is None:
                process.communicate(timeout=5)

    for index, result in enumerate(results):
        if result.returncode != 0:
            continue
        _restore_and_verify_claim(
            result,
            restore_target=tmp_path / f"restored-{index}.sqlite3",
        )

    assert len(results) == 2
    failures = [result for result in results if result.returncode != 0]
    if failures:
        successes = [result for result in results if result.returncode == 0]
        expected_collision = (
            len(failures) == 1
            and len(successes) == 1
            and EXPECTED_COLLISION_ERROR in failures[0].stderr
            and successes[0].artifact is not None
            and successes[0].artifact.name == EXPECTED_ARTIFACT_NAME
        )
        if expected_collision:
            raise ConcurrentBackupCollision(
                "same-timestamp backup CLIs collided through their shared paths: "
                + "; ".join(
                    f"stdout={result.stdout!r}, stderr={result.stderr!r}"
                    for result in failures
                )
            )
        raise AssertionError(
            "concurrent backup failed for an unrecognized reason: "
            + "; ".join(
                f"stdout={result.stdout!r}, stderr={result.stderr!r}"
                for result in failures
            )
        )
    artifacts = [result.artifact for result in results]
    if artifacts[0] == artifacts[1]:
        claims = [result.claim for result in results]
        if claims.count("written") != 1 or claims.count("reused") != 1:
            raise ConcurrentBackupCollision(
                f"two backup CLIs made ambiguous claims for {artifacts[0]}: {claims}"
            )
    elif [result.claim for result in results] != ["written", "written"]:
        raise ConcurrentBackupCollision(
            "distinct concurrent backup artifacts were not both claimed as written"
        )
