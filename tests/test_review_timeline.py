from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginSubmissionSnapshot, ReviewCommentSeverity
from app.models.review_evidence import (
    ReviewEvidenceFinding,
    ReviewEvidenceRun,
    ReviewEvidenceSource,
    ReviewEvidenceStatus,
    ReviewEvidenceWaiver,
)
from app.models.review_job import ReviewJob, ReviewJobStatus
from tests.conftest import create_test_user, grant_permission
from tests.test_review_workspace import auth, create_submitted_review, login


pytestmark = pytest.mark.asyncio


async def test_author_timeline_merges_review_job_evidence_and_waiver_without_duplicate_completion(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "timeline_owner",
        "timeline-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "timeline_reviewer",
        "timeline-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submitted = await create_submitted_review(
        client,
        await login(client, owner.username),
        slug="timeline-completed",
    )
    snapshot = await db_session.get(
        PluginSubmissionSnapshot,
        submitted["current_snapshot_id"],
    )
    assert snapshot is not None

    queued_at = datetime(2026, 7, 28, 1, 0)
    started_at = queued_at
    evidence_at = queued_at
    job_completed_at = queued_at
    waiver_at = queued_at + timedelta(minutes=4)
    revoked_at = queued_at + timedelta(minutes=5)
    evidence = ReviewEvidenceRun(
        snapshot_id=snapshot.id,
        source=ReviewEvidenceSource.DETERMINISTIC,
        check_id="python.ruff",
        provider="market-ruff",
        external_run_id="timeline-completed-1",
        commit_sha=snapshot.resolved_commit,
        status=ReviewEvidenceStatus.FAILED,
        config_version="ruff-v1",
        report_digest="a" * 64,
        completed_at=evidence_at,
        created_at=evidence_at,
        findings=[
            ReviewEvidenceFinding(
                tool="ruff",
                rule_id="F401",
                severity=ReviewCommentSeverity.MINOR,
                target_path="plugin.py",
                start_line=1,
                message="unused import",
            ),
        ],
    )
    db_session.add(evidence)
    await db_session.flush()
    db_session.add(
        ReviewJob(
            snapshot_id=snapshot.id,
            requested_by=owner.id,
            check_id="python.ruff",
            evidence_run_id=evidence.id,
            status=ReviewJobStatus.COMPLETED,
            attempt_count=1,
            created_at=queued_at,
            updated_at=job_completed_at,
            started_at=started_at,
            completed_at=job_completed_at,
        )
    )
    db_session.add(
        ReviewEvidenceWaiver(
            evidence_run_id=evidence.id,
            actor_id=reviewer.id,
            reason="Accepted for this release after manual review.",
            created_at=waiver_at,
            revoked_at=revoked_at,
            revoked_by=reviewer.id,
        )
    )
    await db_session.commit()

    response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/timeline",
        headers=auth(await login(client, owner.username)),
    )

    assert response.status_code == 200
    assert {"draft_created", "submitted"}.issubset(
        {item["kind"] for item in response.json()}
    )
    assert next(
        item for item in response.json() if item["kind"] == "draft_created"
    )["next_actor"] == "author"
    assert len({item["id"] for item in response.json()}) == len(response.json())
    automatic_items = [
        item
        for item in response.json()
        if item["kind"].startswith("check_") or item["kind"].startswith("waiver_")
    ]
    assert [item["kind"] for item in automatic_items] == [
        "check_queued",
        "check_started",
        "check_completed",
        "waiver_created",
        "waiver_revoked",
    ]
    assert automatic_items[2]["outcome"] == "failed"
    assert automatic_items[2]["finding_count"] == 1
    assert datetime.fromisoformat(automatic_items[2]["occurred_at"]) == evidence_at.replace(
        tzinfo=UTC
    )
    assert sum(item["kind"] == "check_completed" for item in automatic_items) == 1


async def test_timeline_authorizes_owner_and_reviewer_and_only_admin_sees_raw_job_failure(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "timeline_failure_owner",
        "timeline-failure-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "timeline_failure_reviewer",
        "timeline-failure-reviewer@example.com",
    )
    outsider = await create_test_user(
        db_session,
        "timeline_outsider",
        "timeline-outsider@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submitted = await create_submitted_review(
        client,
        await login(client, owner.username),
        slug="timeline-failed-job",
    )
    failed_at = datetime(2026, 7, 28, 2, 0)
    db_session.add(
        ReviewJob(
            snapshot_id=submitted["current_snapshot_id"],
            requested_by=owner.id,
            check_id="python.ruff",
            status=ReviewJobStatus.FAILED,
            attempt_count=3,
            failure_message="private docker socket path and internal worker details",
            created_at=failed_at - timedelta(minutes=3),
            updated_at=failed_at,
            started_at=failed_at - timedelta(minutes=2),
            completed_at=failed_at,
        )
    )
    await db_session.commit()

    author_response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/timeline",
        headers=auth(await login(client, owner.username)),
    )
    reviewer_response = await client.get(
        f"/api/v1/admin/review/submissions/{submitted['id']}/timeline",
        headers=auth(await login(client, reviewer.username)),
    )
    outsider_response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/timeline",
        headers=auth(await login(client, outsider.username)),
    )

    assert author_response.status_code == 200
    assert reviewer_response.status_code == 200
    assert outsider_response.status_code == 403
    author_failure = next(
        item for item in author_response.json() if item["kind"] == "check_failed"
    )
    reviewer_failure = next(
        item for item in reviewer_response.json() if item["kind"] == "check_failed"
    )
    assert author_failure["detail"] is None
    assert reviewer_failure["detail"] == (
        "private docker socket path and internal worker details"
    )


async def test_timeline_limit_keeps_a_recent_failure_from_an_older_job(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "timeline_limit_owner",
        "timeline-limit-owner@example.com",
    )
    submitted = await create_submitted_review(
        client,
        await login(client, owner.username),
        slug="timeline-limit",
    )
    base = datetime.now(UTC).replace(tzinfo=None)
    old_failed = ReviewJob(
        snapshot_id=submitted["current_snapshot_id"],
        requested_by=owner.id,
        check_id="python.ruff",
        status=ReviewJobStatus.FAILED,
        attempt_count=3,
        failure_message="late terminal failure",
        created_at=base,
        updated_at=base + timedelta(hours=2),
        completed_at=base + timedelta(hours=2),
    )
    db_session.add(old_failed)
    for offset in (10, 20, 30):
        db_session.add(
            ReviewJob(
                snapshot_id=submitted["current_snapshot_id"],
                requested_by=owner.id,
                check_id=f"future.check.{offset}",
                status=ReviewJobStatus.QUEUED,
                attempt_count=0,
                created_at=base + timedelta(minutes=offset),
                updated_at=base + timedelta(minutes=offset),
            )
        )
    await db_session.commit()
    response = await client.get(
        f"/api/v1/review/submissions/{submitted['id']}/timeline?limit=1",
        headers=auth(await login(client, owner.username)),
    )
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["id"] == f"job:{old_failed.id}:failed"
    assert response.json()[0]["kind"] == "check_failed"
