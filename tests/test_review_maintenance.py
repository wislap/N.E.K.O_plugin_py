from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models.plugin_submission import (
    PluginSubmission,
    PluginSubmissionSnapshot,
    PluginReviewCase,
    ReviewCaseStatus,
    ReviewDecision,
    SubmissionStatus,
)
from app.models.review_evidence import (
    ReviewEvidenceFinding,
    ReviewEvidenceRun,
    ReviewEvidenceSource,
    ReviewEvidenceStatus,
    ReviewEvidenceWaiver,
)
from app.models.review_job import ReviewJob, ReviewJobStatus
from app.models.user import User
from app.services.review_maintenance_service import ReviewMaintenanceService
from tests.conftest import create_test_user


pytestmark = pytest.mark.asyncio
NOW = datetime(2026, 7, 19, 12, tzinfo=UTC)


async def submission_snapshot(database, author: User, *, approved: bool = False):
    submission = PluginSubmission(
        author_id=author.id,
        status=SubmissionStatus.CLOSED if approved else SubmissionStatus.IN_REVIEW,
        decision=ReviewDecision.APPROVED if approved else None,
    )
    database.add(submission)
    await database.flush()
    snapshot = PluginSubmissionSnapshot(
        submission_id=submission.id,
        revision_number=1,
        repo_url="https://github.com/example/n.e.k.o_plugin_test",
        resolved_commit="a" * 40,
        plugin_name="test",
        plugin_slug="test",
    )
    database.add(snapshot)
    await database.flush()
    submission.current_snapshot_id = snapshot.id
    if approved:
        database.add(
            PluginReviewCase(
                submission_id=submission.id,
                snapshot_id=snapshot.id,
                status=ReviewCaseStatus.CLOSED,
                decision=ReviewDecision.APPROVED,
            )
        )
    await database.commit()
    return submission, snapshot


async def evidence(database, snapshot_id: int, *, age_days: int, ordinal: int):
    completed_at = NOW - timedelta(days=age_days, seconds=ordinal)
    run = ReviewEvidenceRun(
        snapshot_id=snapshot_id,
        source=ReviewEvidenceSource.DETERMINISTIC,
        provider="ruff",
        external_run_id=f"run-{snapshot_id}-{ordinal}",
        commit_sha="a" * 40,
        status=ReviewEvidenceStatus.FAILED,
        config_version="ruff:test",
        report_digest=f"{ordinal:064x}",
        completed_at=completed_at,
        created_at=completed_at,
    )
    database.add(run)
    await database.flush()
    database.add(
        ReviewEvidenceFinding(
            run_id=run.id,
            tool="ruff",
            rule_id="F401",
            severity="MINOR",
            message="unused import",
        )
    )
    return run


async def test_cleanup_keeps_latest_runs_waivers_and_approved_evidence(db_session):
    admin = await create_test_user(db_session)
    _, current = await submission_snapshot(db_session, admin)
    current_runs = [
        await evidence(db_session, current.id, age_days=120, ordinal=ordinal)
        for ordinal in range(5)
    ]
    waived = current_runs[-1]
    db_session.add(
        ReviewEvidenceWaiver(
            evidence_run_id=waived.id,
            actor_id=admin.id,
            reason="retained audit decision",
        )
    )
    _, approved = await submission_snapshot(db_session, admin, approved=True)
    approved_run = await evidence(db_session, approved.id, age_days=365, ordinal=99)
    await db_session.commit()

    service = ReviewMaintenanceService(
        keep_runs_per_snapshot=3,
        evidence_retention_days=90,
        job_retention_days=30,
    )
    preview = await service.cleanup(db_session, now=NOW, dry_run=True)
    assert preview.deleted_evidence_run_count == 1

    result = await service.cleanup(db_session, now=NOW, dry_run=False)
    assert result.deleted_evidence_run_count == 1
    remaining = set((await db_session.scalars(select(ReviewEvidenceRun.id))).all())
    assert {run.id for run in current_runs[:3]} <= remaining
    assert waived.id in remaining
    assert approved_run.id in remaining
    assert await db_session.scalar(select(func.count()).select_from(ReviewEvidenceFinding)) == 5


async def test_cleanup_keeps_historical_approval_evidence_after_new_revision(db_session):
    admin = await create_test_user(db_session)
    submission, approved_snapshot = await submission_snapshot(
        db_session, admin, approved=True
    )
    approved_runs = [
        await evidence(db_session, approved_snapshot.id, age_days=365, ordinal=value)
        for value in range(4)
    ]
    revised = PluginSubmissionSnapshot(
        submission_id=submission.id,
        revision_number=2,
        repo_url="https://github.com/example/n.e.k.o_plugin_test",
        resolved_commit="b" * 40,
        plugin_name="test",
        plugin_slug="test",
    )
    db_session.add(revised)
    await db_session.flush()
    submission.current_snapshot_id = revised.id
    submission.decision = None
    submission.status = SubmissionStatus.IN_REVIEW
    await db_session.commit()

    result = await ReviewMaintenanceService(
        keep_runs_per_snapshot=1,
        evidence_retention_days=90,
    ).cleanup(db_session, now=NOW, dry_run=True)

    assert result.deleted_evidence_run_count == 0
    assert len(approved_runs) == 4


async def test_cleanup_only_removes_expired_terminal_jobs(db_session):
    admin = await create_test_user(db_session)
    _, snapshot = await submission_snapshot(db_session, admin)
    old = NOW - timedelta(days=60)
    recent = NOW - timedelta(days=1)
    jobs = [
        ReviewJob(
            snapshot_id=snapshot.id,
            requested_by=admin.id,
            status=ReviewJobStatus.COMPLETED,
            completed_at=old,
            created_at=old,
            updated_at=old,
        ),
        ReviewJob(
            snapshot_id=snapshot.id,
            requested_by=admin.id,
            status=ReviewJobStatus.FAILED,
            completed_at=recent,
            created_at=recent,
            updated_at=recent,
        ),
        ReviewJob(
            snapshot_id=snapshot.id,
            requested_by=admin.id,
            status=ReviewJobStatus.RUNNING,
            created_at=old,
            updated_at=old,
        ),
    ]
    db_session.add_all(jobs)
    await db_session.commit()

    service = ReviewMaintenanceService(job_retention_days=30)
    stats = await service.stats(db_session, now=NOW)
    assert stats.job_count == 3
    assert stats.cleanup_eligible_job_count == 1

    await service.cleanup(db_session, now=NOW, dry_run=False)
    remaining = set((await db_session.scalars(select(ReviewJob.id))).all())
    assert jobs[0].id not in remaining
    assert jobs[1].id in remaining
    assert jobs[2].id in remaining


async def test_admin_can_read_maintenance_stats_but_endpoint_has_no_cleanup_write(
    db_session,
    client,
):
    admin = await create_test_user(db_session, is_admin=True)
    response = await client.get(
        "/api/v1/admin/review/maintenance/stats",
        headers={"Authorization": f"Bearer test-ory-token:{admin.username}"},
    )
    assert response.status_code == 200
    assert response.json()["keep_runs_per_snapshot"] == 3

    cleanup = await client.post(
        "/api/v1/admin/review/maintenance/cleanup",
        headers={"Authorization": f"Bearer test-ory-token:{admin.username}"},
    )
    assert cleanup.status_code == 404


async def test_stats_uses_count_only_queries_not_cleanup_candidate_lists(db_session):
    class CountOnlyMaintenance(ReviewMaintenanceService):
        async def _eligible_ids(self, *args, **kwargs):
            raise AssertionError("stats must not materialize cleanup candidate ids")

    stats = await CountOnlyMaintenance().stats(db_session, now=NOW)

    assert stats.cleanup_eligible_job_count == 0
    assert stats.cleanup_eligible_evidence_run_count == 0
