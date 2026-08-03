from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.review_evidence import (
    ReviewEvidenceRun,
    ReviewEvidenceSource,
    ReviewEvidenceStatus,
)
from app.models.review_job import ReviewJob, ReviewJobStatus
from app.services.review_worker_presence_service import ReviewWorkerPresenceService
from tests.conftest import create_test_user, grant_permission

pytestmark = pytest.mark.asyncio


def auth(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


async def test_admin_operations_reports_queue_throughput_and_failure_rate(
    client: AsyncClient,
    db_session: AsyncSession,
):
    reviewer = await create_test_user(
        db_session,
        "operations_reviewer",
        "operations-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    now = datetime.now(UTC).replace(tzinfo=None)
    error_evidence = ReviewEvidenceRun(
        snapshot_id=906,
        source=ReviewEvidenceSource.DETERMINISTIC,
        provider="market-ruff",
        external_run_id="operations-error-evidence",
        commit_sha="a" * 40,
        status=ReviewEvidenceStatus.ERROR,
        config_version="ruff-policy-v1",
        report_digest="b" * 64,
        completed_at=now - timedelta(minutes=30),
    )
    db_session.add(error_evidence)
    await db_session.flush()
    db_session.add_all(
        [
            ReviewJob(
                snapshot_id=901,
                requested_by=reviewer.id,
                status=ReviewJobStatus.QUEUED,
                attempt_count=1,
                next_attempt_at=now + timedelta(minutes=5),
                created_at=now - timedelta(minutes=20),
                updated_at=now - timedelta(minutes=20),
            ),
            ReviewJob(
                snapshot_id=902,
                requested_by=reviewer.id,
                status=ReviewJobStatus.RUNNING,
                attempt_count=1,
                lease_owner="worker-one",
                lease_token="lease-one",
                lease_expires_at=now + timedelta(minutes=10),
                created_at=now - timedelta(minutes=10),
                updated_at=now - timedelta(minutes=5),
                started_at=now - timedelta(minutes=5),
            ),
            ReviewJob(
                snapshot_id=903,
                requested_by=reviewer.id,
                status=ReviewJobStatus.COMPLETED,
                attempt_count=1,
                created_at=now - timedelta(hours=2),
                updated_at=now - timedelta(hours=1),
                completed_at=now - timedelta(hours=1),
            ),
            ReviewJob(
                snapshot_id=904,
                requested_by=reviewer.id,
                status=ReviewJobStatus.FAILED,
                attempt_count=1,
                failure_message="Docker daemon unavailable",
                created_at=now - timedelta(hours=3),
                updated_at=now - timedelta(hours=2),
                completed_at=now - timedelta(hours=2),
            ),
            ReviewJob(
                snapshot_id=905,
                requested_by=reviewer.id,
                status=ReviewJobStatus.FAILED,
                attempt_count=1,
                created_at=now - timedelta(days=3),
                updated_at=now - timedelta(days=2),
                completed_at=now - timedelta(days=2),
            ),
            ReviewJob(
                snapshot_id=906,
                requested_by=reviewer.id,
                evidence_run_id=error_evidence.id,
                status=ReviewJobStatus.COMPLETED,
                attempt_count=1,
                created_at=now - timedelta(hours=1),
                updated_at=now - timedelta(minutes=30),
                completed_at=now - timedelta(minutes=30),
            ),
        ]
    )
    await db_session.commit()

    response = await client.get(
        "/api/v1/admin/review/operations",
        headers=auth("operations_reviewer"),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["queue"] == {
        "queued": 1,
        "running": 1,
        "retry_scheduled": 1,
        "next_retry_at": (now + timedelta(minutes=5)).isoformat() + "Z",
        "completed_last_24h": 2,
        "failed_last_24h": 2,
        "terminal_last_24h": 3,
        "failure_rate_last_24h": 2 / 3,
        "oldest_queued_at": (now - timedelta(minutes=20)).isoformat() + "Z",
    }
    assert body["active_jobs"] == [
        {
            "job_id": 2,
            "snapshot_id": 902,
                "check_id": "plugin.verify",
            "worker_id": "worker-one",
            "started_at": (now - timedelta(minutes=5)).isoformat() + "Z",
            "lease_expires_at": (now + timedelta(minutes=10)).isoformat() + "Z",
        }
    ]
    assert body["workers"] == []
    assert body["maintenance"]["job_count"] == 6


async def test_non_reviewer_cannot_read_review_operations(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "operations_user", "operations-user@example.com")

    response = await client.get(
        "/api/v1/admin/review/operations",
        headers=auth("operations_user"),
    )

    assert response.status_code == 403


async def test_operations_classifies_worker_heartbeats_without_creating_history(
    client: AsyncClient,
    db_session: AsyncSession,
):
    reviewer = await create_test_user(
        db_session,
        "worker_operations_reviewer",
        "worker-operations-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    now = datetime.now(UTC)
    presence = ReviewWorkerPresenceService()
    healthy = await presence.register(db_session, worker_id="healthy-worker", now=now)
    active_job = ReviewJob(
        snapshot_id=911,
        requested_by=reviewer.id,
        status=ReviewJobStatus.RUNNING,
        attempt_count=1,
        lease_owner="healthy-worker",
        lease_token="healthy-worker-lease",
        lease_expires_at=now.replace(tzinfo=None) + timedelta(minutes=10),
        created_at=now.replace(tzinfo=None) - timedelta(minutes=1),
        updated_at=now.replace(tzinfo=None),
        started_at=now.replace(tzinfo=None),
    )
    db_session.add(active_job)
    await db_session.commit()
    await presence.heartbeat(
        db_session,
        worker_id="healthy-worker",
        incarnation_id=healthy.incarnation_id,
        current_job_id=active_job.id,
        now=now + timedelta(seconds=1),
    )
    await presence.register(
        db_session,
        worker_id="stale-worker",
        now=now - timedelta(minutes=2),
    )
    offline = await presence.register(db_session, worker_id="offline-worker", now=now)
    await presence.mark_offline(
        db_session,
        worker_id="offline-worker",
        incarnation_id=offline.incarnation_id,
        now=now + timedelta(seconds=1),
    )

    response = await client.get(
        "/api/v1/admin/review/operations",
        headers=auth("worker_operations_reviewer"),
    )

    assert response.status_code == 200
    workers = {worker["worker_id"]: worker for worker in response.json()["workers"]}
    assert workers["healthy-worker"]["health"] == "healthy"
    assert workers["healthy-worker"]["activity"] == "running"
    assert workers["healthy-worker"]["current_job_id"] == active_job.id
    assert workers["stale-worker"]["health"] == "stale"
    assert workers["offline-worker"]["health"] == "offline"
    assert workers["offline-worker"]["stopped_at"] is not None

    await presence.register(
        db_session,
        worker_id="offline-worker",
        now=now + timedelta(seconds=2),
    )
    refreshed = await client.get(
        "/api/v1/admin/review/operations",
        headers=auth("worker_operations_reviewer"),
    )
    refreshed_workers = {
        worker["worker_id"]: worker for worker in refreshed.json()["workers"]
    }
    assert len(refreshed_workers) == 3
    assert refreshed_workers["offline-worker"]["health"] == "healthy"
    assert refreshed_workers["offline-worker"]["stopped_at"] is None


async def test_old_worker_incarnation_cannot_overwrite_or_stop_its_replacement(
    db_session: AsyncSession,
):
    presence = ReviewWorkerPresenceService()
    now = datetime.now(UTC)
    old = await presence.register(db_session, worker_id="rolling-worker", now=now)
    old_incarnation_id = old.incarnation_id
    replacement = await presence.register(
        db_session,
        worker_id="rolling-worker",
        now=now + timedelta(seconds=1),
    )
    replacement_incarnation_id = replacement.incarnation_id

    with pytest.raises(RuntimeError, match="incarnation"):
        await presence.heartbeat(
            db_session,
            worker_id="rolling-worker",
            incarnation_id=old_incarnation_id,
            current_job_id=None,
            now=now + timedelta(seconds=2),
        )
    stopped = await presence.mark_offline(
        db_session,
        worker_id="rolling-worker",
        incarnation_id=old_incarnation_id,
        now=now + timedelta(seconds=3),
    )

    assert stopped is None
    current = await presence.heartbeat(
        db_session,
        worker_id="rolling-worker",
        incarnation_id=replacement_incarnation_id,
        current_job_id=None,
        now=now + timedelta(seconds=4),
    )
    assert current.incarnation_id == replacement_incarnation_id
    assert current.stopped_at is None


async def test_register_retires_worker_ids_not_seen_for_thirty_days(
    db_session: AsyncSession,
):
    presence = ReviewWorkerPresenceService()
    now = datetime.now(UTC)
    retired = await presence.register(
        db_session,
        worker_id="retired-worker",
        now=now - timedelta(days=31),
    )

    await presence.register(db_session, worker_id="current-worker", now=now)

    assert await db_session.get(type(retired), "retired-worker") is None
