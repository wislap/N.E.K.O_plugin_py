from __future__ import annotations

import os
from pathlib import Path
import signal
import shutil
import sqlite3
import subprocess
import sys
import textwrap
import time

import pytest

from tests.sqlite_process_helpers import REPOSITORY


class RestoreMixedSnapshotsAfterKill(AssertionError):
    """A killed restore paired a replacement main DB with previous WAL state."""


def _create_marker_database(database: Path, marker: str) -> None:
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE restore_crash_fixture (marker TEXT NOT NULL UNIQUE)"
        )
        connection.execute(
            "INSERT INTO restore_crash_fixture(marker) VALUES (?)", (marker,)
        )
        connection.commit()


def _install_authentic_stale_sidecars(database: Path) -> dict[str, bytes]:
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("CREATE TABLE stale_restore_fixture (payload BLOB NOT NULL)")
        connection.execute(
            "INSERT INTO stale_restore_fixture(payload) VALUES (zeroblob(65536))"
        )
        connection.commit()
        captured = {
            suffix: Path(f"{database}{suffix}").read_bytes()
            for suffix in ("-wal", "-shm")
        }
    finally:
        connection.close()

    # Model sidecars left by a killed server without keeping a live SQLite
    # connection open while the documented restore CLI is running.
    for suffix, contents in captured.items():
        Path(f"{database}{suffix}").write_bytes(contents)
    return captured


def _build_replace_pause_library(directory: Path, compiler: str) -> Path:
    source = directory / "pause_after_replace.c"
    library = directory / "pause_after_replace.so"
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

            static int should_pause(const char *path) {
                const char *target = getenv("NEKO_TEST_PAUSE_AFTER_REPLACE");
                if (target == NULL || path == NULL) {
                    return 0;
                }
                size_t path_length = strlen(path);
                size_t target_length = strlen(target);
                return path_length >= target_length &&
                       strcmp(path + path_length - target_length, target) == 0;
            }

            static void pause_after_replace(void) {
                const char *ready = getenv("NEKO_TEST_REPLACE_READY");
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
                if (result == 0 && should_pause(new_path)) {
                    pause_after_replace();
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
                if (result == 0 && should_pause(new_path)) {
                    pause_after_replace();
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
        pytest.skip(f"the replace fault-injection library cannot be built: {error}")
    if compiled.returncode != 0:
        pytest.skip(
            "the replace fault-injection library cannot be built: "
            f"{compiled.stderr.strip()}"
        )
    return library


def _wait_until_replace_is_paused(
    process: subprocess.Popen[str],
    ready: Path,
) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if ready.exists() and ready.read_text(encoding="utf-8") == "ready":
            return
        if process.poll() is not None:
            _, stderr = process.communicate(timeout=10)
            raise AssertionError(
                "process exited before reaching the filesystem fault boundary: "
                f"exit={process.returncode}, stderr={stderr!r}"
            )
        time.sleep(0.005)
    process.kill()
    process.communicate(timeout=10)
    raise AssertionError("process did not reach the replace boundary in 10 seconds")


def _require_replace_fault_injection(directory: Path) -> Path:
    if sys.platform != "linux":
        pytest.skip("the restore SIGKILL boundary test requires Linux LD_PRELOAD")
    compiler = shutil.which("cc")
    if compiler is None:
        pytest.skip("the restore SIGKILL boundary test requires a C compiler")

    library = _build_replace_pause_library(directory, compiler)
    probe_source = directory / "fault-hook-probe-source"
    probe_target = directory / "fault-hook-probe-target"
    probe_ready = directory / "fault-hook-probe-ready"
    probe_source.write_bytes(b"replace-hook-probe")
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
            "NEKO_TEST_PAUSE_AFTER_REPLACE": probe_target.name,
            "NEKO_TEST_REPLACE_READY": str(probe_ready),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        try:
            _wait_until_replace_is_paused(process, probe_ready)
        except AssertionError as error:
            pytest.skip(f"process-level replace fault injection is unavailable: {error}")
        assert probe_target.read_bytes() == b"replace-hook-probe"
        assert not probe_source.exists()
        process.kill()
        stdout, stderr = process.communicate(timeout=10)
        assert process.returncode == -signal.SIGKILL, (stdout, stderr)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)
    return library


@pytest.mark.xfail(
    strict=True,
    raises=RestoreMixedSnapshotsAfterKill,
    reason=(
        "Project-N-E-K-O/N.E.K.O-PluginMarket#59: SIGKILL after replacing the "
        "main database leaves previous WAL/SHM that SQLite applies to the new snapshot"
    ),
)
def test_sigkill_after_database_replace_leaves_one_startable_snapshot(
    tmp_path: Path,
) -> None:
    replacement = tmp_path / "replacement.sqlite3"
    target = tmp_path / "market.sqlite3"
    _create_marker_database(replacement, "replacement-snapshot")
    _create_marker_database(target, "previous-snapshot")
    stale_sidecars = _install_authentic_stale_sidecars(target)
    previous_database = target.read_bytes()
    pause_library = _require_replace_fault_injection(tmp_path)
    replace_ready = tmp_path / "replace-ready"
    for suffix, contents in stale_sidecars.items():
        assert Path(f"{target}{suffix}").read_bytes() == contents

    process = subprocess.Popen(
        [
            sys.executable,
            "scripts/restore_sqlite.py",
            str(replacement),
            "--database",
            str(target),
            "--force",
        ],
        cwd=REPOSITORY,
        env={
            **os.environ,
            "ENVIRONMENT": "development",
            "LD_PRELOAD": str(pause_library),
            "NEKO_TEST_PAUSE_AFTER_REPLACE": target.name,
            "NEKO_TEST_REPLACE_READY": str(replace_ready),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_until_replace_is_paused(process, replace_ready)

        # The process is paused at the filesystem boundary immediately after
        # the main database rename returns. A fixed implementation may already
        # have made the sidecars safe before reaching this point.
        assert target.read_bytes() == replacement.read_bytes()

        process.kill()
        stdout, stderr = process.communicate(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)

    assert process.returncode == -signal.SIGKILL, (stdout, stderr)
    assert "restored" not in stdout

    # A crash-safe force restore must leave either the complete previous
    # snapshot or the complete replacement snapshot, never a main database
    # paired with another snapshot's WAL/SHM files.
    target_after_kill = target.read_bytes()
    sidecars_after_kill = {
        suffix: (
            Path(f"{target}{suffix}").read_bytes()
            if Path(f"{target}{suffix}").exists()
            else None
        )
        for suffix in stale_sidecars
    }
    previous_snapshot_is_intact = target_after_kill == previous_database and all(
        sidecars_after_kill[suffix] == contents
        for suffix, contents in stale_sidecars.items()
    )
    replacement_snapshot_is_complete = (
        target_after_kill == replacement.read_bytes()
        and all(contents is None for contents in sidecars_after_kill.values())
    )
    replacement_has_previous_sidecars = (
        target_after_kill == replacement.read_bytes()
        and all(
            sidecars_after_kill[suffix] == contents
            for suffix, contents in stale_sidecars.items()
        )
    )
    with sqlite3.connect(target) as connection:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
        marker = connection.execute(
            "SELECT marker FROM restore_crash_fixture"
        ).fetchone()
        stale_table = connection.execute(
            "SELECT name FROM sqlite_master WHERE name = 'stale_restore_fixture'"
        ).fetchone()
        connection.execute(
            "INSERT INTO restore_crash_fixture(marker) VALUES ('post-crash-write')"
        )
        connection.commit()

    assert integrity == ("ok",)
    with sqlite3.connect(target) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute(
            "SELECT marker FROM restore_crash_fixture ORDER BY marker"
        ).fetchall() == [
            ("post-crash-write",),
            marker,
        ]

    if replacement_has_previous_sidecars:
        if marker == ("replacement-snapshot",) and stale_table == (
            "stale_restore_fixture",
        ):
            raise RestoreMixedSnapshotsAfterKill(
                "the replacement marker and the previous snapshot's WAL-only table "
                "were both visible after restart while integrity_check returned ok"
            )
        raise AssertionError(
            "replacement main database retained exact previous sidecars but did not "
            "match the known #59 mixed-snapshot shape: "
            f"{marker=}, {stale_table=}"
        )

    assert previous_snapshot_is_intact or replacement_snapshot_is_complete, {
        "target_is_previous": target_after_kill == previous_database,
        "target_is_replacement": target_after_kill == replacement.read_bytes(),
        "sidecar_presence": {
            suffix: contents is not None
            for suffix, contents in sidecars_after_kill.items()
        },
    }
    if previous_snapshot_is_intact:
        assert marker == ("previous-snapshot",)
        assert stale_table == ("stale_restore_fixture",)
    else:
        assert marker == ("replacement-snapshot",)
        assert stale_table is None
