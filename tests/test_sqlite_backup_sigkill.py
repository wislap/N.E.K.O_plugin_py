from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import textwrap
import time

import pytest

from app.services.readiness_service import expected_migration_heads
from tests.sqlite_process_helpers import REPOSITORY, migrate_to_head


_STAMP = "20260806-123456"
_ARCHIVE_NAME = f"plugin_market-{_STAMP}.db.gz"
_FROZEN_BACKUP = """
from datetime import UTC, datetime as real_datetime
import sys

import scripts.backup_sqlite as backup_sqlite

class FrozenDateTime:
    @classmethod
    def now(cls, timezone):
        assert timezone is UTC
        return real_datetime(2026, 8, 6, 12, 34, 56, tzinfo=UTC)

backup_sqlite.datetime = FrozenDateTime
sys.argv = ["backup_sqlite.py", *sys.argv[1:]]
backup_sqlite.main()
"""


def _create_source(database: Path) -> None:
    migrate_to_head(database)
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE backup_crash_fixture (marker TEXT NOT NULL UNIQUE)"
        )
        connection.execute(
            "INSERT INTO backup_crash_fixture(marker) VALUES (?)",
            ("snapshot-before-backup",),
        )
        connection.commit()


def _build_archive_publish_pause_library(directory: Path, compiler: str) -> Path:
    source = directory / "pause_after_archive_publish.c"
    library = directory / "pause_after_archive_publish.so"
    source.write_text(
        textwrap.dedent(
            r"""
            #define _GNU_SOURCE
            #include <dlfcn.h>
            #include <fcntl.h>
            #include <signal.h>
            #include <stdlib.h>
            #include <string.h>
            #include <unistd.h>

            static int matches_target(const char *path) {
                const char *target = getenv("NEKO_TEST_PAUSE_AFTER_ARCHIVE_RENAME");
                if (target == NULL || path == NULL) {
                    return 0;
                }
                size_t path_length = strlen(path);
                size_t target_length = strlen(target);
                return path_length >= target_length &&
                       strcmp(path + path_length - target_length, target) == 0;
            }

            static void pause_after_publish(void) {
                const char *ready = getenv("NEKO_TEST_ARCHIVE_RENAME_READY");
                if (ready != NULL) {
                    int descriptor = open(ready, O_CREAT | O_WRONLY | O_TRUNC, 0600);
                    if (descriptor >= 0) {
                        write(descriptor, "ready", 5);
                        close(descriptor);
                    }
                }
                for (;;) {
                    pause();
                }
            }

            int rename(const char *old_path, const char *new_path) {
                static int (*real_rename)(const char *, const char *) = NULL;
                if (real_rename == NULL) {
                    real_rename = dlsym(RTLD_NEXT, "rename");
                }
                int result = real_rename(old_path, new_path);
                if (result == 0 && matches_target(new_path)) {
                    pause_after_publish();
                }
                return result;
            }

            int renameat(
                int old_directory_fd,
                const char *old_path,
                int new_directory_fd,
                const char *new_path
            ) {
                static int (*real_renameat)(
                    int, const char *, int, const char *
                ) = NULL;
                if (real_renameat == NULL) {
                    real_renameat = dlsym(RTLD_NEXT, "renameat");
                }
                int result = real_renameat(
                    old_directory_fd,
                    old_path,
                    new_directory_fd,
                    new_path
                );
                if (result == 0 && matches_target(new_path)) {
                    pause_after_publish();
                }
                return result;
            }
            """
        ),
        encoding="utf-8",
    )
    try:
        compiled = subprocess.run(
            [
                compiler,
                "-shared",
                "-fPIC",
                "-O2",
                "-o",
                str(library),
                str(source),
                "-ldl",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        pytest.skip(f"the archive publication fault hook cannot be built: {error}")
    if compiled.returncode != 0:
        pytest.skip(
            "the archive publication fault hook cannot be built: "
            f"{compiled.stderr.strip()}"
        )
    return library


def _wait_for_pause(process: subprocess.Popen[str], ready: Path) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if ready.exists() and ready.read_text(encoding="utf-8") == "ready":
            return
        if process.poll() is not None:
            stdout, stderr = process.communicate(timeout=10)
            raise AssertionError(
                "backup exited before the archive publication boundary: "
                f"exit={process.returncode}, stdout={stdout!r}, stderr={stderr!r}"
            )
        time.sleep(0.005)
    process.kill()
    process.communicate(timeout=10)
    raise AssertionError("backup did not reach archive publication within 10 seconds")


def _require_archive_publish_fault_injection(directory: Path) -> Path:
    if sys.platform != "linux":
        pytest.skip("the backup SIGKILL boundary test requires Linux LD_PRELOAD")
    compiler = shutil.which("cc")
    if compiler is None:
        pytest.skip("the backup SIGKILL boundary test requires a C compiler")

    library = _build_archive_publish_pause_library(directory, compiler)
    probe_source = directory / "archive-hook-probe-source"
    probe_target = directory / "archive-hook-probe-target"
    probe_ready = directory / "archive-hook-probe-ready"
    probe_source.write_bytes(b"archive-hook-probe")
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import os, sys; os.replace(sys.argv[1], sys.argv[2])",
            str(probe_source),
            str(probe_target),
        ],
        env={
            **os.environ,
            "LD_PRELOAD": str(library),
            "NEKO_TEST_PAUSE_AFTER_ARCHIVE_RENAME": probe_target.name,
            "NEKO_TEST_ARCHIVE_RENAME_READY": str(probe_ready),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        try:
            _wait_for_pause(process, probe_ready)
        except AssertionError as error:
            pytest.skip(f"process-level archive rename hook is unavailable: {error}")
        assert probe_target.read_bytes() == b"archive-hook-probe"
        assert not probe_source.exists()
        process.kill()
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == -signal.SIGKILL, (stdout, stderr)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)
    return library


def _backup_command(database: Path, output_directory: Path) -> list[str]:
    return [
        sys.executable,
        "-c",
        _FROZEN_BACKUP,
        "--database",
        str(database),
        "--output-dir",
        str(output_directory),
    ]


def test_backup_retry_after_sigkill_during_publication_converges_same_timestamp(
    tmp_path: Path,
) -> None:
    """An interrupted unclaimed archive is replaced by one complete snapshot."""
    source = tmp_path / "source.sqlite3"
    output_directory = tmp_path / "backups"
    restored = tmp_path / "restored.sqlite3"
    ready = tmp_path / "archive-renamed"
    _create_source(source)
    pause_library = _require_archive_publish_fault_injection(tmp_path)
    archive = output_directory / _ARCHIVE_NAME
    checksum_file = archive.with_suffix(archive.suffix + ".sha256")

    interrupted = subprocess.Popen(
        _backup_command(source, output_directory),
        cwd=REPOSITORY,
        env={
            **os.environ,
            "ENVIRONMENT": "development",
            "LD_PRELOAD": str(pause_library),
            "NEKO_TEST_PAUSE_AFTER_ARCHIVE_RENAME": _ARCHIVE_NAME,
            "NEKO_TEST_ARCHIVE_RENAME_READY": str(ready),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for_pause(interrupted, ready)
        assert archive.is_file()
        assert not checksum_file.exists()

        interrupted.kill()
        interrupted_stdout, interrupted_stderr = interrupted.communicate(timeout=10)
    finally:
        if interrupted.poll() is None:
            interrupted.kill()
            interrupted.communicate(timeout=10)

    assert interrupted.returncode == -signal.SIGKILL
    assert interrupted_stdout == ""
    assert interrupted_stderr == ""
    assert archive.is_file()
    assert not checksum_file.exists()
    interrupted_archive = archive.read_bytes()
    interrupted_archive_hash = hashlib.sha256(interrupted_archive).hexdigest()

    with sqlite3.connect(source) as connection:
        connection.execute(
            "INSERT INTO backup_crash_fixture(marker) VALUES (?)",
            ("committed-after-interruption",),
        )
        connection.commit()

    retry = subprocess.run(
        _backup_command(source, output_directory),
        cwd=REPOSITORY,
        env={
            **os.environ,
            "ENVIRONMENT": "development",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert retry.returncode == 0, retry.stderr
    assert retry.stdout.strip() == f"backup written: {archive}"
    assert retry.stderr == ""
    assert sorted(path.name for path in output_directory.iterdir()) == [
        _ARCHIVE_NAME,
        f"{_ARCHIVE_NAME}.sha256",
    ]
    final_archive = archive.read_bytes()
    final_archive_hash = hashlib.sha256(final_archive).hexdigest()
    assert final_archive != interrupted_archive
    assert final_archive_hash != interrupted_archive_hash
    assert checksum_file.read_text(encoding="utf-8").split() == [
        final_archive_hash,
        _ARCHIVE_NAME,
    ]

    restore = subprocess.run(
        [
            sys.executable,
            "scripts/restore_sqlite.py",
            str(archive),
            "--database",
            str(restored),
        ],
        cwd=REPOSITORY,
        env={**os.environ, "ENVIRONMENT": "development"},
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert restore.returncode == 0, restore.stderr
    assert restore.stdout.strip() == f"restored {archive} -> {restored}"
    assert restore.stderr == ""

    with sqlite3.connect(restored) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert {
            row[0]
            for row in connection.execute("SELECT version_num FROM alembic_version")
        } == expected_migration_heads()
        assert connection.execute(
            "SELECT marker FROM backup_crash_fixture ORDER BY marker"
        ).fetchall() == [
            ("committed-after-interruption",),
            ("snapshot-before-backup",),
        ]
