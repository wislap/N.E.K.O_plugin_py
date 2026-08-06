"""Mixed HTTP pressure across rolling Market backend process restarts.

Two independent Uvicorn processes share one migrated SQLite WAL database.  All
workload mutations cross the public HTTP boundary; direct database access is
limited to fixture seeding and final durability/integrity auditing.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import signal
import sqlite3
import subprocess
import threading
from typing import Any, Callable, cast

import httpx
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.core.time import utc_now
from app.models.notification import Notification
from app.models.plugin import Plugin, PluginStatus
from app.models.user import User
from tests.sqlite_process_helpers import migrate_to_head
from tests.test_backend_process_wal_restart import (
    ACCESS_TOKEN,
    AUTH_USER_ID,
    _assert_database_health,
    _ExternalAuthHandler,
    _ExternalAuthServer,
    _reserved_listener,
    _start_backend,
    _stop_backend,
    _wait_until_ready,
)


NOTIFICATION_COUNT = 12
INITIAL_SUBMISSION_COUNT = 8
IN_FLIGHT_SUBMISSION_COUNT = 3
POST_RESTART_SUBMISSION_COUNT = 1
EXPECTED_SUBMISSION_COUNT = (
    INITIAL_SUBMISSION_COUNT
    + IN_FLIGHT_SUBMISSION_COUNT
    + POST_RESTART_SUBMISSION_COUNT
)
EXPECTED_DOWNLOAD_COUNT = 12 + 8 + 4 + 4 + 8


@dataclass(frozen=True)
class _SeededRows:
    plugin_id: int
    notification_ids: tuple[int, ...]


@dataclass(frozen=True)
class _Operation:
    label: str
    client: httpx.Client
    method: str
    path: str
    payload: dict[str, Any] | None = None


class _InFlightWriteBarrier:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._remaining = 0
        self.all_arrived = threading.Event()
        self.release = threading.Event()

    def arm(self, count: int) -> None:
        with self._lock:
            self._remaining = count
            self.all_arrived.clear()
            self.release.clear()

    def wait_if_armed(self) -> None:
        with self._lock:
            if self._remaining == 0:
                return
            self._remaining -= 1
            if self._remaining == 0:
                self.all_arrived.set()
        if not self.release.wait(timeout=10):
            raise TimeoutError("in-flight write barrier was not released")


class _BarrierAuthServer(_ExternalAuthServer):
    write_barrier: _InFlightWriteBarrier


class _BarrierAuthHandler(_ExternalAuthHandler):
    def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler contract
        server = cast(_BarrierAuthServer, self.server)
        if self.path == "/admin/oauth2/introspect":
            server.write_barrier.wait_if_armed()
        super().do_POST()


def _seed_rows(database: Path) -> _SeededRows:
    engine = create_engine(f"sqlite:///{database}")

    @event.listens_for(engine, "connect")
    def configure_sqlite(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
        finally:
            cursor.close()

    now = utc_now()
    try:
        with Session(engine) as session:
            user = User(
                username="backend-wal-restart-user",
                email="backend-wal-restart@example.com",
                auth_user_id=AUTH_USER_ID,
                ory_subject="kratos-backend-wal-restart",
                is_active=True,
                email_verified_at=now,
            )
            session.add(user)
            session.flush()

            plugin = Plugin(
                name="Mixed WAL Pressure Plugin",
                slug="mixed_wal_pressure",
                description="Public download counter fixture for two Uvicorn processes.",
                short_description="Mixed WAL pressure fixture",
                author_id=user.id,
                author_name=user.username,
                repo_url=(
                    "https://github.com/Project-N-E-K-O/"
                    "n.e.k.o_plugin_mixed_wal_pressure"
                ),
                repo_branch="main",
                tags=[],
                download_count=0,
                likes=0,
                rating_average=0,
                rating_count=0,
                status=PluginStatus.APPROVED,
                is_featured=0,
                published_at=now,
            )
            session.add(plugin)
            session.flush()

            notifications = [
                Notification(
                    user_id=user.id,
                    type="system",
                    title=f"Rolling restart audit {index}",
                    content="Must remain durable while either backend is replaced.",
                    target_url="/notifications",
                    dedupe_key=f"wal-mixed-pressure:{index}",
                    is_read=False,
                    created_at=now,
                )
                for index in range(NOTIFICATION_COUNT)
            ]
            session.add_all(notifications)
            session.commit()
            return _SeededRows(
                plugin_id=plugin.id,
                notification_ids=tuple(item.id for item in notifications),
            )
    finally:
        engine.dispose()


def _send_operation(operation: _Operation) -> tuple[str, httpx.Response]:
    kwargs = {"json": operation.payload} if operation.payload is not None else {}
    response = operation.client.request(
        operation.method,
        operation.path,
        **kwargs,
    )
    return operation.label, response


def _run_operations(operations: list[_Operation]) -> list[tuple[str, httpx.Response]]:
    with ThreadPoolExecutor(max_workers=min(16, len(operations))) as executor:
        return list(executor.map(_send_operation, operations, timeout=20))


def _assert_status(
    results: list[tuple[str, httpx.Response]],
    *,
    prefix: str,
    expected: int,
) -> list[httpx.Response]:
    matching = [response for label, response in results if label.startswith(prefix)]
    assert matching, f"no operations matched {prefix!r}"
    assert [response.status_code for response in matching] == [expected] * len(matching), [
        (response.status_code, response.text) for response in matching
    ]
    return matching


def _draft_payload(index: int) -> dict[str, Any]:
    slug = f"mixed_process_{index}"
    return {
        "repo_url": (
            "https://github.com/Project-N-E-K-O/"
            f"n.e.k.o_plugin_{slug}"
        ),
        "plugin_name": f"Mixed Process {index}",
        "plugin_slug": slug,
        "description": f"Initial mixed-process draft {index}.",
        "submitted_ref": "main",
        "resolved_commit": f"{index + 1:040x}",
    }


def _audit_exact_database_state(
    database: Path,
    *,
    seeded: _SeededRows,
    submission_ids: set[int],
) -> None:
    with sqlite3.connect(database) as connection:
        plugin_download_count = connection.execute(
            "SELECT download_count FROM plugins WHERE id = ?",
            (seeded.plugin_id,),
        ).fetchone()
        notification_audit = connection.execute(
            """
            SELECT COUNT(*), SUM(is_read), COUNT(read_at), COUNT(dismissed_at),
                   COUNT(DISTINCT dedupe_key)
            FROM notifications
            WHERE user_id = (SELECT id FROM users WHERE auth_user_id = ?)
            """,
            (AUTH_USER_ID,),
        ).fetchone()
        persisted_submission_ids = {
            row[0]
            for row in connection.execute("SELECT id FROM plugin_submissions")
        }
        snapshot_count = connection.execute(
            "SELECT COUNT(*) FROM plugin_submission_snapshots"
        ).fetchone()
        initial_snapshot_slugs = {
            row[0]
            for row in connection.execute(
                """
                SELECT plugin_slug
                FROM plugin_submission_snapshots
                WHERE revision_number = 1
                """
            )
        }
        event_rows = connection.execute(
            """
            SELECT submission_id, lower(event_type)
            FROM plugin_review_events
            ORDER BY id
            """
        ).fetchall()

    assert plugin_download_count == (EXPECTED_DOWNLOAD_COUNT,)
    assert notification_audit == (
        NOTIFICATION_COUNT,
        NOTIFICATION_COUNT,
        NOTIFICATION_COUNT,
        0,
        NOTIFICATION_COUNT,
    )
    assert persisted_submission_ids == submission_ids
    assert snapshot_count == (EXPECTED_SUBMISSION_COUNT * 2,)
    assert initial_snapshot_slugs == {
        f"mixed_process_{index}" for index in range(EXPECTED_SUBMISSION_COUNT)
    }

    events_by_submission = {submission_id: [] for submission_id in submission_ids}
    for submission_id, event_type in event_rows:
        events_by_submission[submission_id].append(event_type)
    assert events_by_submission == {
        submission_id: ["draft_created", "draft_updated"]
        for submission_id in submission_ids
    }


def test_two_backends_preserve_mixed_http_writes_during_rolling_restart(
    tmp_path: Path,
) -> None:
    database = tmp_path / "backend-wal-mixed-pressure.sqlite3"
    migrate_to_head(database)
    seeded = _seed_rows(database)

    listener_a = _reserved_listener()
    listener_b = _reserved_listener()
    base_url_a = f"http://127.0.0.1:{listener_a.getsockname()[1]}"
    base_url_b = f"http://127.0.0.1:{listener_b.getsockname()[1]}"
    backend_a: subprocess.Popen[str] | None = None
    backend_b: subprocess.Popen[str] | None = None
    clients: list[httpx.Client] = []

    write_barrier = _InFlightWriteBarrier()
    external = _BarrierAuthServer(("127.0.0.1", 0), _BarrierAuthHandler)
    external.write_barrier = write_barrier
    external.base_url = f"http://127.0.0.1:{external.server_address[1]}"
    external_thread = threading.Thread(target=external.serve_forever, daemon=True)
    external_thread_started = False
    in_flight_executor: ThreadPoolExecutor | None = None
    primary_error: BaseException | None = None

    submission_payloads: dict[int, dict[str, Any]] = {}
    try:
        external_thread.start()
        external_thread_started = True
        backend_a = _start_backend(
            database,
            external_base_url=external.base_url,
            listener=listener_a,
        )
        _wait_until_ready(backend_a, base_url_a)
        backend_b = _start_backend(
            database,
            external_base_url=external.base_url,
            listener=listener_b,
        )
        _wait_until_ready(backend_b, base_url_b)

        public_a = httpx.Client(base_url=base_url_a, timeout=5)
        public_b = httpx.Client(base_url=base_url_b, timeout=5)
        author_a = httpx.Client(
            base_url=base_url_a,
            headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            timeout=5,
        )
        author_b = httpx.Client(
            base_url=base_url_b,
            headers={"Authorization": f"Bearer {ACCESS_TOKEN}"},
            timeout=5,
        )
        clients.extend([public_a, public_b, author_a, author_b])
        public_clients = (public_a, public_b)
        author_clients = (author_a, author_b)

        initial_operations = [
            _Operation(
                f"download-initial-{index}",
                public_clients[index % 2],
                "POST",
                f"/api/v1/plugins/{seeded.plugin_id}/download",
            )
            for index in range(12)
        ]
        initial_operations.extend(
            _Operation(
                f"notification-read-initial-{index}",
                author_clients[index % 2],
                "POST",
                f"/api/v1/notifications/{notification_id}/read",
            )
            for index, notification_id in enumerate(seeded.notification_ids[:6])
        )
        initial_operations.extend(
            _Operation(
                f"draft-create-initial-{index}",
                author_clients[index % 2],
                "POST",
                "/api/v1/review/submissions/drafts",
                _draft_payload(index),
            )
            for index in range(INITIAL_SUBMISSION_COUNT)
        )
        initial_results = _run_operations(initial_operations)
        _assert_status(initial_results, prefix="download-initial-", expected=200)
        _assert_status(
            initial_results,
            prefix="notification-read-initial-",
            expected=200,
        )
        created = _assert_status(
            initial_results,
            prefix="draft-create-initial-",
            expected=201,
        )
        for response in created:
            payload = response.json()
            submission_payloads[payload["id"]] = payload

        steady_operations = [
            _Operation(
                f"download-steady-{index}",
                public_clients[(index + 1) % 2],
                "POST",
                f"/api/v1/plugins/{seeded.plugin_id}/download",
            )
            for index in range(8)
        ]
        for index, (submission_id, payload) in enumerate(
            sorted(submission_payloads.items())
        ):
            steady_operations.extend(
                [
                    _Operation(
                        f"draft-update-initial-{submission_id}",
                        author_clients[(index + 1) % 2],
                        "PUT",
                        f"/api/v1/review/submissions/{submission_id}/draft",
                        {"description": f"Durable revision for {payload['current_snapshot']['plugin_slug']}."},
                    ),
                    _Operation(
                        f"draft-detail-initial-{submission_id}",
                        author_clients[index % 2],
                        "GET",
                        f"/api/v1/review/submissions/{submission_id}",
                    ),
                ]
            )
        steady_operations.extend(
            [
                _Operation(
                    "notification-list-steady",
                    author_a,
                    "GET",
                    "/api/v1/notifications",
                ),
                _Operation(
                    "notification-count-steady",
                    author_b,
                    "GET",
                    "/api/v1/notifications/unread-count",
                ),
                _Operation(
                    "submission-mine-steady-a",
                    author_a,
                    "GET",
                    "/api/v1/review/submissions/mine",
                ),
                _Operation(
                    "submission-mine-steady-b",
                    author_b,
                    "GET",
                    "/api/v1/review/submissions/mine",
                ),
            ]
        )
        steady_results = _run_operations(steady_operations)
        _assert_status(steady_results, prefix="download-steady-", expected=200)
        _assert_status(steady_results, prefix="draft-update-initial-", expected=200)
        _assert_status(steady_results, prefix="draft-detail-initial-", expected=200)
        _assert_status(steady_results, prefix="notification-", expected=200)
        _assert_status(steady_results, prefix="submission-mine-", expected=200)

        write_barrier.arm(IN_FLIGHT_SUBMISSION_COUNT)
        in_flight_executor = ThreadPoolExecutor(
            max_workers=IN_FLIGHT_SUBMISSION_COUNT
        )
        in_flight_operations = [
            _Operation(
                f"draft-create-in-flight-{index}",
                author_a,
                "POST",
                "/api/v1/review/submissions/drafts",
                _draft_payload(INITIAL_SUBMISSION_COUNT + index),
            )
            for index in range(IN_FLIGHT_SUBMISSION_COUNT)
        ]
        in_flight_futures = [
            in_flight_executor.submit(_send_operation, operation)
            for operation in in_flight_operations
        ]
        assert write_barrier.all_arrived.wait(timeout=5), (
            "all writes directed to backend A must reach Auth introspection "
            "before it is killed"
        )

        killed_returncode = _stop_backend(backend_a, abruptly=True)
        assert killed_returncode == -signal.SIGKILL
        backend_a = None
        write_barrier.release.set()

        interrupted_operations: list[_Operation] = []
        for operation, future in zip(
            in_flight_operations,
            in_flight_futures,
            strict=True,
        ):
            try:
                _, response = future.result(timeout=7)
            except (httpx.HTTPError, TimeoutError):
                interrupted_operations.append(operation)
                continue
            if response.status_code == 201:
                payload = response.json()
                submission_payloads[payload["id"]] = payload
            else:
                interrupted_operations.append(operation)

        assert len(interrupted_operations) == IN_FLIGHT_SUBMISSION_COUNT, (
            "every write held in flight at backend A is allowed to fail after SIGKILL "
            "and must be retried through backend B"
        )
        in_flight_executor.shutdown(wait=True, cancel_futures=True)
        in_flight_executor = None

        retry_results = _run_operations(
            [
                _Operation(
                    operation.label.replace("in-flight", "retry-on-b"),
                    author_b,
                    operation.method,
                    operation.path,
                    operation.payload,
                )
                for operation in interrupted_operations
            ]
        )
        retried_drafts = _assert_status(
            retry_results,
            prefix="draft-create-retry-on-b-",
            expected=201,
        )
        for response in retried_drafts:
            payload = response.json()
            submission_payloads[payload["id"]] = payload

        while_a_is_down = [
            _Operation(
                f"download-during-stop-{index}",
                public_b,
                "POST",
                f"/api/v1/plugins/{seeded.plugin_id}/download",
            )
            for index in range(4)
        ]
        while_a_is_down.extend(
            [
                _Operation(
                    "notification-count-during-stop",
                    author_b,
                    "GET",
                    "/api/v1/notifications/unread-count",
                ),
                _Operation(
                    "submission-mine-during-stop",
                    author_b,
                    "GET",
                    "/api/v1/review/submissions/mine",
                ),
                _Operation(
                    "plugin-detail-during-stop",
                    public_b,
                    "GET",
                    f"/api/v1/plugins/{seeded.plugin_id}",
                ),
            ]
        )
        down_results = _run_operations(while_a_is_down)
        _assert_status(down_results, prefix="download-during-stop-", expected=200)
        _assert_status(down_results, prefix="notification-", expected=200)
        _assert_status(down_results, prefix="submission-", expected=200)
        _assert_status(down_results, prefix="plugin-", expected=200)

        backend_a = _start_backend(
            database,
            external_base_url=external.base_url,
            listener=listener_a,
        )
        during_restart = [
            _Operation(
                f"download-during-restart-{index}",
                public_b,
                "POST",
                f"/api/v1/plugins/{seeded.plugin_id}/download",
            )
            for index in range(4)
        ]
        during_restart.extend(
            [
                _Operation(
                    "notification-list-during-restart",
                    author_b,
                    "GET",
                    "/api/v1/notifications",
                ),
                _Operation(
                    "submission-mine-during-restart",
                    author_b,
                    "GET",
                    "/api/v1/review/submissions/mine",
                ),
            ]
        )
        restart_results = _run_operations(during_restart)
        _assert_status(
            restart_results,
            prefix="download-during-restart-",
            expected=200,
        )
        _assert_status(restart_results, prefix="notification-", expected=200)
        _assert_status(restart_results, prefix="submission-", expected=200)
        _wait_until_ready(backend_a, base_url_a)

        restarted_operations = [
            _Operation(
                f"download-restarted-{index}",
                public_clients[index % 2],
                "POST",
                f"/api/v1/plugins/{seeded.plugin_id}/download",
            )
            for index in range(8)
        ]
        restarted_operations.extend(
            _Operation(
                f"notification-read-restarted-{index}",
                author_clients[index % 2],
                "POST",
                f"/api/v1/notifications/{notification_id}/read",
            )
            for index, notification_id in enumerate(seeded.notification_ids[6:])
        )
        restarted_operations.extend(
            _Operation(
                f"draft-create-restarted-{index}",
                author_clients[index % 2],
                "POST",
                "/api/v1/review/submissions/drafts",
                _draft_payload(
                    INITIAL_SUBMISSION_COUNT
                    + IN_FLIGHT_SUBMISSION_COUNT
                    + index
                ),
            )
            for index in range(POST_RESTART_SUBMISSION_COUNT)
        )
        restarted_results = _run_operations(restarted_operations)
        _assert_status(restarted_results, prefix="download-restarted-", expected=200)
        _assert_status(
            restarted_results,
            prefix="notification-read-restarted-",
            expected=200,
        )
        restarted_drafts = _assert_status(
            restarted_results,
            prefix="draft-create-restarted-",
            expected=201,
        )
        for response in restarted_drafts:
            payload = response.json()
            submission_payloads[payload["id"]] = payload

        new_submission_ids = sorted(submission_payloads)[INITIAL_SUBMISSION_COUNT:]
        final_write_results = _run_operations(
            [
                _Operation(
                    f"draft-update-restarted-{submission_id}",
                    author_clients[index % 2],
                    "PUT",
                    f"/api/v1/review/submissions/{submission_id}/draft",
                    {"description": f"Durable revision after restart {submission_id}."},
                )
                for index, submission_id in enumerate(new_submission_ids)
            ]
        )
        _assert_status(
            final_write_results,
            prefix="draft-update-restarted-",
            expected=200,
        )

        assert len(submission_payloads) == EXPECTED_SUBMISSION_COUNT
        expected_submission_ids = set(submission_payloads)
        for client in author_clients:
            notifications = client.get("/api/v1/notifications")
            unread = client.get("/api/v1/notifications/unread-count")
            mine = client.get("/api/v1/review/submissions/mine?page_size=100")
            assert notifications.status_code == unread.status_code == mine.status_code == 200
            assert len(notifications.json()) == NOTIFICATION_COUNT
            assert all(item["is_read"] is True for item in notifications.json())
            assert unread.json() == {"count": 0}
            assert mine.json()["total"] == EXPECTED_SUBMISSION_COUNT
            assert {item["id"] for item in mine.json()["items"]} == expected_submission_ids

        for index, submission_id in enumerate(sorted(expected_submission_ids)):
            detail = author_clients[index % 2].get(
                f"/api/v1/review/submissions/{submission_id}"
            )
            assert detail.status_code == 200, detail.text
            payload = detail.json()
            assert payload["status"] == "draft"
            assert [snapshot["revision_number"] for snapshot in payload["snapshots"]] == [1, 2]
            assert [item["event_type"] for item in payload["events"]] == [
                "draft_created",
                "draft_updated",
            ]

        for client in public_clients:
            plugin = client.get(f"/api/v1/plugins/{seeded.plugin_id}")
            assert plugin.status_code == 200, plugin.text
            assert plugin.json()["download_count"] == EXPECTED_DOWNLOAD_COUNT
    except BaseException as error:
        primary_error = error
        raise
    finally:
        cleanup_errors: list[tuple[str, BaseException]] = []

        def cleanup(label: str, action: Callable[[], object]) -> None:
            try:
                action()
            except BaseException as error:
                cleanup_errors.append((label, error))

        cleanup("release in-flight write barrier", write_barrier.release.set)
        if in_flight_executor is not None:
            cleanup(
                "stop in-flight request executor",
                lambda: in_flight_executor.shutdown(
                    wait=True,
                    cancel_futures=True,
                ),
            )
        for index, client in enumerate(clients):
            cleanup(f"close HTTP client {index}", client.close)
        if backend_a is not None:
            cleanup(
                "stop backend A",
                lambda: _stop_backend(backend_a, abruptly=True),
            )
        if backend_b is not None:
            cleanup(
                "stop backend B",
                lambda: _stop_backend(backend_b, abruptly=False),
            )
        if external_thread_started:
            cleanup("shutdown Auth server", external.shutdown)
        cleanup("close Auth server", external.server_close)

        def join_external_thread() -> None:
            if not external_thread_started:
                return
            external_thread.join(timeout=5)
            assert not external_thread.is_alive(), "Auth server thread did not stop"

        cleanup("join Auth server thread", join_external_thread)
        cleanup("close backend A listener", listener_a.close)
        cleanup("close backend B listener", listener_b.close)

        if cleanup_errors:
            if primary_error is not None:
                for label, error in cleanup_errors:
                    primary_error.add_note(f"cleanup failed ({label}): {error!r}")
            else:
                for label, error in cleanup_errors:
                    error.add_note(f"cleanup step: {label}")
                raise BaseExceptionGroup(
                    "rolling restart cleanup failed",
                    [error for _, error in cleanup_errors],
                )

    _assert_database_health(database)
    _audit_exact_database_state(
        database,
        seeded=seeded,
        submission_ids=set(submission_payloads),
    )
