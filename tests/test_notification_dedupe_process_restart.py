from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from urllib.parse import quote

import pytest
from sqlalchemy import delete

from app.core import security as security_module
from app.models.notification import Notification
from tests.test_real_sqlite_end_to_end import (
    RealSqliteMarket,
    assert_real_sqlite_is_healthy,
    real_sqlite_market,
)


pytestmark = pytest.mark.asyncio

AUTHOR_TOKEN = "notification-dedupe-restart-author-token"
REVIEWER_TOKEN = "notification-dedupe-restart-reviewer-token"
AUTHOR_AUTH_USER_ID = "notification-dedupe-restart-author"
REVIEWER_AUTH_USER_ID = "notification-dedupe-restart-reviewer"


_PROCESS_DELIVERY = r"""
import asyncio
import json
from pathlib import Path
import sys
import time

from sqlalchemy import event, select

from app.core.database import AsyncSessionLocal, engine
from app.models.plugin_submission import PluginSubmission
from app.services.review_notification_service import review_notification_service


async def main() -> None:
    submission_id = int(sys.argv[1])
    reviewer_id = int(sys.argv[2])
    case_id = int(sys.argv[3])
    ready = Path(sys.argv[4])
    start_gate = Path(sys.argv[5])
    preinsert = Path(sys.argv[6])
    insert_gate = Path(sys.argv[7])
    synchronize_insert = sys.argv[8] == "true"

    delivery_state = {"dedupe_select_seen": False, "insert_seen": False}

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def synchronize_notification_insert(
        _connection,
        _cursor,
        statement,
        _parameters,
        _context,
        _executemany,
    ) -> None:
        normalized = " ".join(statement.casefold().split())
        if (
            normalized.startswith("select ")
            and " from notifications " in normalized
            and "notifications.dedupe_key" in normalized
        ):
            delivery_state["dedupe_select_seen"] = True
        if not normalized.startswith("insert into notifications"):
            return
        if not delivery_state["dedupe_select_seen"]:
            raise RuntimeError("notification INSERT occurred before the dedupe SELECT")
        delivery_state["insert_seen"] = True
        if not synchronize_insert:
            return

        preinsert.touch()
        deadline = time.monotonic() + 10
        while not insert_gate.exists():
            if time.monotonic() >= deadline:
                raise TimeoutError("notification INSERT overlap gate was not released")
            time.sleep(0.01)

    ready.touch()
    deadline = time.monotonic() + 10
    while not start_gate.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError("notification delivery start gate was not released")
        await asyncio.sleep(0.01)

    async with AsyncSessionLocal() as database:
        submission = await database.scalar(
            select(PluginSubmission).where(PluginSubmission.id == submission_id)
        )
        if submission is None:
            raise RuntimeError(f"submission {submission_id} is missing")
        await review_notification_service.review_started(
            database,
            submission=submission,
            reviewer_id=reviewer_id,
            case_id=case_id,
        )
        await database.commit()

    await engine.dispose()
    print(json.dumps({
        "delivered": True,
        "case_id": case_id,
        "dedupe_select_seen": delivery_state["dedupe_select_seen"],
        "insert_seen": delivery_state["insert_seen"],
    }), flush=True)


asyncio.run(main())
"""


def authorization(token: str = AUTHOR_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def introspection_payload(
    *,
    auth_user_id: str,
    identity_id: str,
    email: str,
    username: str,
) -> dict:
    return {
        "active": True,
        "sub": auth_user_id,
        "scope": "openid email profile",
        "client_id": "neko-plugin-market-web-dev",
        "ext": {
            "sub": auth_user_id,
            "auth_user_id": auth_user_id,
            "identity_id": identity_id,
            "email": email,
            "email_verified": True,
            "name": username,
            "preferred_username": username,
        },
    }


async def create_submitted_review(system: RealSqliteMarket) -> dict:
    draft_response = await system.client.post(
        "/api/v1/review/submissions/drafts",
        headers=authorization(),
        json={
            "repo_url": "https://github.com/neko/n.e.k.o_plugin_dedupe_restart",
            "plugin_name": "Notification Dedupe Restart",
            "plugin_slug": "dedupe_restart",
            "description": "Replay one notification event across process restarts.",
            "submitted_ref": "main",
            "resolved_commit": "d" * 40,
        },
    )
    assert draft_response.status_code == 201, draft_response.text
    draft = draft_response.json()

    submitted_response = await system.client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers=authorization(),
        json={"note": "Ready for duplicate event delivery."},
    )
    assert submitted_response.status_code == 200, submitted_response.text
    return submitted_response.json()


async def wait_until_all_exist(
    paths: list[Path],
    processes: list[subprocess.Popen[str]],
    *,
    label: str,
    timeout: float = 10,
) -> None:
    deadline = time.monotonic() + timeout
    while not all(path.exists() for path in paths):
        for index, process in enumerate(processes):
            if process.poll() is None:
                continue
            stdout, stderr = process.communicate()
            raise AssertionError(
                f"notification worker {index} exited before {label}: "
                f"returncode={process.returncode} stdout={stdout!r} stderr={stderr!r}"
            )
        if time.monotonic() >= deadline:
            missing = [str(path) for path in paths if not path.exists()]
            raise AssertionError(
                f"notification delivery workers did not reach {label}: {missing}"
            )
        await asyncio.sleep(0.02)


async def communicate(
    process: subprocess.Popen[str],
    *,
    timeout: float = 10,
) -> tuple[str, str]:
    return await asyncio.to_thread(process.communicate, timeout=timeout)


async def terminate_and_drain(
    processes: list[subprocess.Popen[str]],
    communication_tasks: list[asyncio.Task[tuple[str, str]]],
) -> list[BaseException]:
    cleanup_errors: list[BaseException] = []
    for process in processes:
        try:
            if process.poll() is None:
                process.kill()
        except BaseException as cleanup_error:
            cleanup_errors.append(cleanup_error)

    task_results = await asyncio.gather(
        *communication_tasks,
        return_exceptions=True,
    )
    retry_indices = (
        [
            index
            for index, result in enumerate(task_results)
            if isinstance(result, BaseException)
        ]
        if communication_tasks
        else list(range(len(processes)))
    )
    retry_results = await asyncio.gather(
        *(
            asyncio.to_thread(processes[index].communicate)
            for index in retry_indices
        ),
        return_exceptions=True,
    )
    cleanup_errors.extend(
        result for result in retry_results if isinstance(result, BaseException)
    )
    return cleanup_errors


async def deliver_from_process_wave(
    tmp_path: Path,
    *,
    database_path: Path,
    submission_id: int,
    reviewer_id: int,
    case_id: int,
    wave: int,
    synchronize_insert: bool,
    process_count: int = 4,
) -> list[dict]:
    start_gate = tmp_path / f"delivery-wave-{wave}.start-gate"
    insert_gate = tmp_path / f"delivery-wave-{wave}.insert-gate"
    ready_paths = [
        tmp_path / f"delivery-wave-{wave}-worker-{index}.ready"
        for index in range(process_count)
    ]
    preinsert_paths = [
        tmp_path / f"delivery-wave-{wave}-worker-{index}.preinsert"
        for index in range(process_count)
    ]
    environment = os.environ.copy()
    environment.update(
        {
            "DATABASE_URL": f"sqlite+aiosqlite:///{database_path}",
            "ENVIRONMENT": "development",
        }
    )
    project_root = Path(__file__).resolve().parents[1]
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                _PROCESS_DELIVERY,
                str(submission_id),
                str(reviewer_id),
                str(case_id),
                str(ready),
                str(start_gate),
                str(preinsert),
                str(insert_gate),
                "true" if synchronize_insert else "false",
            ],
            cwd=project_root,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for ready, preinsert in zip(ready_paths, preinsert_paths, strict=True)
    ]

    communication_tasks: list[asyncio.Task[tuple[str, str]]] = []
    try:
        await wait_until_all_exist(
            ready_paths,
            processes,
            label="the start gate",
        )
        start_gate.touch()
        if synchronize_insert:
            await wait_until_all_exist(
                preinsert_paths,
                processes,
                label="the post-dedupe-SELECT/pre-INSERT barrier",
            )
            insert_gate.touch()

        communication_tasks = [
            asyncio.create_task(communicate(process)) for process in processes
        ]
        outputs = await asyncio.gather(*communication_tasks)
    except BaseException as primary_error:
        cleanup_errors = await terminate_and_drain(
            processes,
            communication_tasks,
        )
        for cleanup_error in cleanup_errors:
            primary_error.add_note(
                f"worker cleanup error: {type(cleanup_error).__name__}: {cleanup_error}"
            )
        raise

    failures = [
        (process.returncode, stdout, stderr)
        for process, (stdout, stderr) in zip(processes, outputs, strict=True)
        if process.returncode != 0
    ]
    assert failures == []
    return [json.loads(stdout) for stdout, _stderr in outputs]


async def test_duplicate_review_event_is_deduplicated_across_process_restarts(
    real_sqlite_market: RealSqliteMarket,
    monkeypatch,
    tmp_path: Path,
):
    """Independent backend lifetimes replaying one event retain one audit row."""
    system = real_sqlite_market

    token_claims = {
        AUTHOR_TOKEN: introspection_payload(
            auth_user_id=AUTHOR_AUTH_USER_ID,
            identity_id="kratos-notification-dedupe-restart-author",
            email="notification-dedupe-restart-author@example.test",
            username="notification-dedupe-restart-author",
        ),
        REVIEWER_TOKEN: introspection_payload(
            auth_user_id=REVIEWER_AUTH_USER_ID,
            identity_id="kratos-notification-dedupe-restart-reviewer",
            email="notification-dedupe-restart-reviewer@example.test",
            username="notification-dedupe-restart-reviewer",
        ),
    }

    async def fake_introspect(token: str) -> dict:
        return token_claims.get(token, {"active": False})

    async def fake_fetch_access(auth_user_id: str | None) -> set[str]:
        if auth_user_id == REVIEWER_AUTH_USER_ID:
            return {"plugin:review"}
        return set()

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)
    monkeypatch.setattr(
        security_module.auth_authorization_service,
        "_fetch_access",
        fake_fetch_access,
    )

    submitted = await create_submitted_review(system)
    reviewer_projection = await system.client.get(
        "/api/v1/admin/permissions/users/me",
        headers=authorization(REVIEWER_TOKEN),
    )
    assert reviewer_projection.status_code == 200, reviewer_projection.text
    reviewer_id = reviewer_projection.json()["user_id"]

    started_response = await system.client.post(
        f"/api/v1/admin/review/submissions/{submitted['id']}/start",
        headers=authorization(REVIEWER_TOKEN),
        json={"note": "Create the real review event before replaying its delivery."},
    )
    assert started_response.status_code == 200, started_response.text
    started = started_response.json()
    assert started["status"] == "in_review"
    review_case = started["current_review_case"]
    assert review_case["id"] == started["current_review_case_id"]
    assert review_case["opened_by"] == reviewer_id
    case_id = review_case["id"]

    initial_notifications = await system.client.get(
        "/api/v1/notifications",
        headers=authorization(),
    )
    assert initial_notifications.status_code == 200
    assert len(initial_notifications.json()) == 1
    initial_notification = initial_notifications.json()[0]
    expected_dedupe_key = f"review:{submitted['id']}:case:{case_id}:started"

    # Public admin-start is the only supported way to create a real reviewer,
    # review case and review-started event, and it atomically creates the first
    # notification. Delete exactly that one notification as narrowly-scoped test
    # fixture setup so the process race below exercises first delivery for the
    # already-persisted real event. The review case and event rows remain intact;
    # no other notification/audit row is altered.
    async with system.sessions() as fixture_database:
        deleted = await fixture_database.execute(
            delete(Notification).where(
                Notification.id == initial_notification["id"],
                Notification.user_id == submitted["author_id"],
                Notification.dedupe_key == expected_dedupe_key,
            )
        )
        assert deleted.rowcount == 1
        await fixture_database.commit()

    empty_after_fixture_reset = await system.client.get(
        "/api/v1/notifications",
        headers=authorization(),
    )
    assert empty_after_fixture_reset.status_code == 200
    assert empty_after_fixture_reset.json() == []

    database_path = Path(system.engine.url.database)

    await system.engine.dispose()
    first_wave = await deliver_from_process_wave(
        tmp_path,
        database_path=database_path,
        submission_id=submitted["id"],
        reviewer_id=reviewer_id,
        case_id=case_id,
        wave=1,
        synchronize_insert=True,
    )
    first_visible = await system.client.get(
        "/api/v1/notifications",
        headers=authorization(),
    )
    assert first_visible.status_code == 200
    assert len(first_visible.json()) == 1
    first_notification_id = first_visible.json()[0]["id"]

    await system.engine.dispose()
    second_wave = await deliver_from_process_wave(
        tmp_path,
        database_path=database_path,
        submission_id=submitted["id"],
        reviewer_id=reviewer_id,
        case_id=case_id,
        wave=2,
        synchronize_insert=False,
    )
    assert first_wave == [
        {
            "delivered": True,
            "case_id": case_id,
            "dedupe_select_seen": True,
            "insert_seen": True,
        }
    ] * 4
    assert second_wave == [
        {
            "delivered": True,
            "case_id": case_id,
            "dedupe_select_seen": True,
            "insert_seen": False,
        }
    ] * 4

    visible = await system.client.get(
        "/api/v1/notifications",
        headers=authorization(),
    )
    unread = await system.client.get(
        "/api/v1/notifications/unread-count",
        headers=authorization(),
    )
    assert visible.status_code == unread.status_code == 200
    assert len(visible.json()) == 1
    notification = visible.json()[0]
    assert notification["id"] == first_notification_id
    assert notification["type"] == "review_handoff"
    assert notification["title"] == "插件申请已开始审核"
    assert notification["target_url"] == (
        f"/my/plugins?submission={submitted['id']}&section=overview"
    )
    assert notification["is_read"] is False
    assert unread.json() == {"count": 1}

    # The public list establishes user-visible behavior. A new read-only SQLite
    # connection is used only for the final invisible audit/uniqueness evidence.
    database_uri = f"file:{quote(database_path.as_posix(), safe='/')}?mode=ro"
    with sqlite3.connect(database_uri, uri=True) as audit_database:
        audit_database.execute("PRAGMA query_only=ON")
        rows = audit_database.execute(
            """
            SELECT n.id, n.type, n.title, n.target_url, n.dedupe_key,
                   n.is_read, n.read_at, n.dismissed_at, u.auth_user_id
            FROM notifications AS n
            JOIN users AS u ON u.id = n.user_id
            WHERE u.auth_user_id = ?
            """,
            (AUTHOR_AUTH_USER_ID,),
        ).fetchall()

    assert rows == [
        (
            notification["id"],
            "review_handoff",
            "插件申请已开始审核",
            f"/my/plugins?submission={submitted['id']}&section=overview",
            expected_dedupe_key,
            0,
            None,
            None,
            AUTHOR_AUTH_USER_ID,
        )
    ]
    await assert_real_sqlite_is_healthy(system)
