"""Process-boundary contention coverage for the production review worker CLI.

Direct SQLite access only constructs a fully migrated queue fixture and observes
lease/presence state that the one-shot CLI does not expose. Two independent
``scripts/run_review_worker.py`` processes perform the claims and job handling;
GitHub is replaced only at its external HTTP proxy boundary.
"""

from __future__ import annotations

import json
from pathlib import Path
import socketserver
import sqlite3
import threading
from typing import NamedTuple, cast

from tests.review_worker_process_helpers import start_worker
from tests.sqlite_process_helpers import migrate_to_head

WORKER_IDS = ("multi-process-worker-a", "multi-process-worker-b")


class _JobState(NamedTuple):
    job_id: int
    snapshot_id: int
    status: str
    attempt_count: int
    lease_owner: str | None
    lease_token: str | None
    lease_expires_at: str | None
    next_attempt_at: str | None
    diagnostic_code: str | None


class _WorkerPresence(NamedTuple):
    worker_id: str
    current_job_id: int | None
    stopped_at: str | None


class _CoordinatingProxy(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    all_requests_received: threading.Event
    release: threading.Event
    request_lines: list[bytes]
    request_lock: threading.Lock


class _CoordinatingProxyHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        server = cast(_CoordinatingProxy, self.server)
        request = self.request.recv(4096)
        with server.request_lock:
            server.request_lines.append(request.splitlines()[0])
            if len(server.request_lines) == len(WORKER_IDS):
                server.all_requests_received.set()
        server.release.wait(timeout=30)


def _seed_two_queued_jobs(database: Path) -> tuple[tuple[int, int], ...]:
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
                "multi-process-owner",
                "multi-process@example.test",
                1,
                0,
                timestamp,
                timestamp,
                "auth-user-multi-process",
            ),
        )

        jobs: list[tuple[int, int]] = []
        for offset in range(2):
            submission_id = 201 + offset
            snapshot_id = 301 + offset
            plugin_slug = f"multi_process_{offset + 1}"
            connection.execute(
                """
                INSERT INTO plugin_submissions (
                    id, author_id, status, created_at, updated_at, submitted_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (submission_id, 101, "SUBMITTED", timestamp, timestamp, timestamp),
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
                    snapshot_id,
                    submission_id,
                    1,
                    f"https://github.com/Project-N-E-K-O/n.e.k.o_plugin_{plugin_slug}",
                    "Project-N-E-K-O",
                    f"n.e.k.o_plugin_{plugin_slug}",
                    "main",
                    str(offset + 1) * 40,
                    f"Multi Process Plugin {offset + 1}",
                    plugin_slug,
                    f"Concurrent worker fixture {offset + 1}.",
                    "[]",
                    "{}",
                    timestamp,
                ),
            )
            connection.execute(
                "UPDATE plugin_submissions SET current_snapshot_id = ? WHERE id = ?",
                (snapshot_id, submission_id),
            )
            cursor = connection.execute(
                """
                INSERT INTO plugin_review_jobs (
                    snapshot_id, requested_by, check_id, status, attempt_count,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (snapshot_id, 101, "plugin.verify", "QUEUED", 0, timestamp, timestamp),
            )
            jobs.append((int(cursor.lastrowid), snapshot_id))
        connection.commit()
    return tuple(jobs)


def _job_states(database: Path) -> list[_JobState]:
    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            """
            SELECT id, snapshot_id, status, attempt_count, lease_owner,
                   lease_token, lease_expires_at, next_attempt_at,
                   diagnostic_code
            FROM plugin_review_jobs
            ORDER BY id
            """
        ).fetchall()
    return [_JobState(*row) for row in rows]


def _worker_presence(database: Path) -> list[_WorkerPresence]:
    with sqlite3.connect(database) as connection:
        rows = connection.execute(
            """
            SELECT worker_id, current_job_id, stopped_at
            FROM plugin_review_workers
            ORDER BY worker_id
            """
        ).fetchall()
    return [_WorkerPresence(*row) for row in rows]


def test_two_worker_processes_claim_each_queued_job_once(tmp_path: Path):
    database = tmp_path / "two-workers.sqlite3"
    migrate_to_head(database)
    seeded_jobs = _seed_two_queued_jobs(database)

    with _CoordinatingProxy(("127.0.0.1", 0), _CoordinatingProxyHandler) as proxy:
        proxy.all_requests_received = threading.Event()
        proxy.release = threading.Event()
        proxy.request_lines = []
        proxy.request_lock = threading.Lock()
        proxy_thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        proxy_thread.start()
        workers = [
            start_worker(
                database,
                proxy_port=proxy.server_address[1],
                worker_id=worker_id,
            )
            for worker_id in WORKER_IDS
        ]
        process_results: list[tuple[str, str]] | None = None
        try:
            reached_boundary = proxy.all_requests_received.wait(timeout=10)
            if not reached_boundary:
                exited = []
                for worker in workers:
                    if worker.poll() is None:
                        exited.append(None)
                    else:
                        stdout, stderr = worker.communicate(timeout=1)
                        exited.append((worker.returncode, stdout, stderr))
                raise AssertionError(
                    "both workers did not reach the external GitHub boundary; "
                    f"exits={exited}"
                )

            in_flight = _job_states(database)
            assert [(job.job_id, job.snapshot_id) for job in in_flight] == list(
                seeded_jobs
            )
            assert [job.status for job in in_flight] == ["RUNNING", "RUNNING"]
            assert [job.attempt_count for job in in_flight] == [1, 1]
            assert {job.lease_owner for job in in_flight} == set(WORKER_IDS)
            assert all(job.lease_token is not None for job in in_flight)
            assert all(job.lease_expires_at is not None for job in in_flight)

            assert len(proxy.request_lines) == 2
            assert all(
                request.startswith(b"CONNECT api.github.com:443 ")
                for request in proxy.request_lines
            )
            proxy.release.set()
            process_results = [worker.communicate(timeout=15) for worker in workers]
        finally:
            proxy.release.set()
            for worker in workers:
                if worker.poll() is None:
                    worker.kill()
                    worker.communicate(timeout=5)
            proxy.shutdown()
            proxy_thread.join(timeout=5)

    assert process_results is not None
    cli_results = []
    for worker, (stdout, stderr) in zip(workers, process_results, strict=True):
        assert worker.returncode == 0, stderr
        cli_results.append(json.loads(stdout.strip()))

    assert {
        (result["job_id"], result["snapshot_id"]) for result in cli_results
    } == set(seeded_jobs)
    assert [result["attempt_count"] for result in cli_results] == [1, 1]
    assert [result["status"] for result in cli_results] == ["queued", "queued"]
    assert [result["evidence_run_id"] for result in cli_results] == [None, None]

    final_jobs = _job_states(database)
    assert [(job.job_id, job.snapshot_id) for job in final_jobs] == list(seeded_jobs)
    assert [job.status for job in final_jobs] == ["QUEUED", "QUEUED"]
    assert [job.attempt_count for job in final_jobs] == [1, 1]
    assert all(job.lease_owner is None for job in final_jobs)
    assert all(job.lease_token is None for job in final_jobs)
    assert all(job.lease_expires_at is None for job in final_jobs)
    assert all(job.next_attempt_at is not None for job in final_jobs)
    assert [job.diagnostic_code for job in final_jobs] == [
        "github_unavailable",
        "github_unavailable",
    ]

    presence = _worker_presence(database)
    assert [worker.worker_id for worker in presence] == list(WORKER_IDS)
    assert [worker.current_job_id for worker in presence] == [None, None]
    assert all(worker.stopped_at is not None for worker in presence)
