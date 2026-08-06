"""Process-boundary recovery coverage for the production review worker CLI.

Direct SQLite writes below only construct a migrated fixture and advance the
expired lease's clock without a 15-minute sleep. Both claims, the retry
transition, and worker presence lifecycle are exercised by independent real
``scripts/run_review_worker.py`` processes against the same database file.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import socketserver
import sqlite3
import subprocess
import sys
import threading
from typing import cast, NamedTuple


REPOSITORY = Path(__file__).resolve().parents[1]
WORKER_ID = "restart-recovery-worker"


class _JobState(NamedTuple):
    status: str
    attempt_count: int
    lease_owner: str | None
    lease_token: str | None
    lease_expires_at: str | None
    next_attempt_at: str | None
    diagnostic_code: str | None


class _HangingProxy(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_received: threading.Event
    release: threading.Event


class _HangingProxyHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        server = cast(_HangingProxy, self.server)
        self.request.recv(4096)
        server.request_received.set()
        server.release.wait(timeout=30)


def _migrate(database: Path) -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPOSITORY,
        env={
            **os.environ,
            "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
            "ENVIRONMENT": "development",
        },
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr


def _seed_queued_job(database: Path) -> int:
    timestamp = "2026-08-06 12:00:00"
    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            """
            INSERT INTO users (
                id, username, email, is_active, must_change_password,
                created_at, updated_at, auth_user_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                101,
                "restart-recovery-owner",
                "restart-recovery@example.test",
                1,
                0,
                timestamp,
                timestamp,
                "auth-user-restart-recovery",
            ),
        )
        connection.execute(
            """
            INSERT INTO plugin_submissions (
                id, author_id, status, created_at, updated_at, submitted_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (201, 101, "SUBMITTED", timestamp, timestamp, timestamp),
        )
        connection.execute(
            """
            INSERT INTO plugin_submission_snapshots (
                id, submission_id, revision_number, repo_url, repo_owner,
                repo_name, submitted_ref, resolved_commit, plugin_name,
                plugin_slug, description, tags, metadata, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                301,
                201,
                1,
                "https://github.com/Project-N-E-K-O/n.e.k.o_plugin_restart_recovery",
                "Project-N-E-K-O",
                "n.e.k.o_plugin_restart_recovery",
                "main",
                "a" * 40,
                "Restart Recovery Plugin",
                "restart_recovery",
                "Real review worker restart recovery fixture.",
                "[]",
                "{}",
                timestamp,
            ),
        )
        connection.execute(
            "UPDATE plugin_submissions SET current_snapshot_id = ? WHERE id = ?",
            (301, 201),
        )
        cursor = connection.execute(
            """
            INSERT INTO plugin_review_jobs (
                snapshot_id, requested_by, check_id, status, attempt_count,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (301, 101, "plugin.verify", "QUEUED", 0, timestamp, timestamp),
        )
        connection.commit()
        return int(cursor.lastrowid)


def _worker_environment(database: Path, *, proxy_port: int) -> dict[str, str]:
    proxy = f"http://127.0.0.1:{proxy_port}"
    return {
        **os.environ,
        "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
        "ENVIRONMENT": "development",
        "REVIEW_JOB_RETRY_DELAY_SECONDS": "0",
        "PYTHONUNBUFFERED": "1",
        "HTTP_PROXY": proxy,
        "HTTPS_PROXY": proxy,
        "ALL_PROXY": proxy,
        "NO_PROXY": "127.0.0.1,localhost",
    }


def _worker_command() -> list[str]:
    return [
        sys.executable,
        "scripts/run_review_worker.py",
        "--worker-id",
        WORKER_ID,
        "--once",
        "--heartbeat-seconds",
        "0.05",
        "--lease-seconds",
        "900",
    ]


def _start_worker(database: Path, *, proxy_port: int) -> subprocess.Popen[str]:
    return subprocess.Popen(
        _worker_command(),
        cwd=REPOSITORY,
        env=_worker_environment(database, proxy_port=proxy_port),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _job_state(database: Path, job_id: int) -> _JobState:
    with sqlite3.connect(database) as connection:
        row = connection.execute(
            """
            SELECT status, attempt_count, lease_owner, lease_token,
                   lease_expires_at, next_attempt_at, diagnostic_code
            FROM plugin_review_jobs
            WHERE id = ?
            """,
            (job_id,),
        ).fetchone()
    assert row is not None
    return _JobState(*row)


def test_killed_worker_job_is_reclaimed_by_a_restarted_process(tmp_path: Path):
    database = tmp_path / "worker-restart.sqlite3"
    _migrate(database)
    job_id = _seed_queued_job(database)
    request_received = threading.Event()
    release = threading.Event()

    with _HangingProxy(("127.0.0.1", 0), _HangingProxyHandler) as proxy:
        proxy.request_received = request_received
        proxy.release = release
        proxy_thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        proxy_thread.start()
        first = _start_worker(database, proxy_port=proxy.server_address[1])
        try:
            assert request_received.wait(timeout=10), (
                "worker did not reach the external GitHub boundary; "
                f"exit={first.poll()}"
            )
            running = _job_state(database, job_id)
            assert running.status == "RUNNING"
            assert running.attempt_count == 1
            assert running.lease_owner == WORKER_ID
            assert running.lease_token is not None
            assert running.lease_expires_at is not None

            first.send_signal(signal.SIGKILL)
            stdout, stderr = first.communicate(timeout=5)
            assert first.returncode == -signal.SIGKILL, (stdout, stderr)
        finally:
            if first.poll() is None:
                first.kill()
                first.communicate(timeout=5)
            release.set()
            proxy.shutdown()
            proxy_thread.join(timeout=5)

    with sqlite3.connect(database) as connection:
        # Fixture-time advancement only: production enforces a 15-minute lease,
        # which is intentionally not shortened by the test.
        connection.execute(
            """
            UPDATE plugin_review_jobs
            SET lease_expires_at = ?
            WHERE id = ?
            """,
            ("2000-01-01 00:00:00", job_id),
        )
        connection.commit()

    restarted = subprocess.run(
        _worker_command(),
        cwd=REPOSITORY,
        env=_worker_environment(database, proxy_port=1),
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert restarted.returncode == 0, restarted.stderr
    output = json.loads(restarted.stdout.strip())
    assert output == {
        "attempt_count": 2,
        "evidence_run_id": None,
        "job_id": job_id,
        "snapshot_id": 301,
        "status": "queued",
    }
    recovered = _job_state(database, job_id)
    assert recovered.status == "QUEUED"
    assert recovered.attempt_count == 2
    assert recovered.lease_owner is None
    assert recovered.lease_token is None
    assert recovered.lease_expires_at is None
    assert recovered.next_attempt_at is not None
    assert recovered.diagnostic_code == "github_unavailable"

    with sqlite3.connect(database) as connection:
        presence = connection.execute(
            """
            SELECT current_job_id, stopped_at
            FROM plugin_review_workers
            WHERE worker_id = ?
            """,
            (WORKER_ID,),
        ).fetchone()
    assert presence is not None
    assert presence[0] is None
    assert presence[1] is not None
