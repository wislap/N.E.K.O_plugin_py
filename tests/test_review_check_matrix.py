from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginSubmissionSnapshot
from app.models.review_check import PLUGIN_VERIFY_CHECK_ID
from app.models.review_evidence import ReviewEvidenceSource, ReviewEvidenceStatus
from app.models.review_job import ReviewJob
from app.services.review_approval_policy import ReviewApprovalPolicy
from app.services.review_check_catalog import ReviewCheckCatalog, ReviewCheckDefinition
from app.services.review_check_matrix import ReviewCheckMatrixService
from app.services.review_evidence_service import (
    ReviewEvidenceReport,
    ReviewEvidenceService,
)
from app.services.review_job_service import ReviewJobService
from app.services.submission_review_service import SubmissionReviewService
from tests.conftest import create_test_user, grant_permission
from tests.review_test_helpers import record_deterministic_review_evidence

pytestmark = pytest.mark.asyncio


def auth(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


async def create_submitted_snapshot(
    client: AsyncClient,
    *,
    owner: str,
    slug: str,
) -> tuple[int, int]:
    draft = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner),
        json={
            "repo_url": f"https://github.com/Project-N-E-K-O/n.e.k.o_plugin_{slug}",
            "plugin_name": "Check Matrix Plugin",
            "plugin_slug": slug,
            "description": "Review check matrix contract test plugin.",
            "submitted_ref": "main",
            "resolved_commit": "a" * 40,
        },
    )
    assert draft.status_code == 201
    submission = draft.json()
    submitted = await client.post(
        f"/api/v1/review/submissions/{submission['id']}/submit",
        headers=auth(owner),
        json={"note": "ready"},
    )
    assert submitted.status_code == 200
    return submission["id"], submission["current_snapshot_id"]


async def test_check_matrix_exposes_required_github_verification_before_and_after_enqueue(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "matrix_owner", "matrix-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "matrix_reviewer",
        "matrix-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="matrix_owner",
        slug="check_matrix",
    )
    matrix_url = (
        f"/api/v1/admin/review/submissions/{submission_id}"
        f"/snapshots/{snapshot_id}/check-matrix"
    )

    initial = await client.get(matrix_url, headers=auth("matrix_reviewer"))
    assert initial.status_code == 200
    assert initial.json() == {
        "snapshot_id": snapshot_id,
        "commit_sha": "a" * 40,
        "checks": [
            {
                "check_id": "plugin.verify",
                "label": "Plugin verification",
                "category": "verification",
                "required": True,
                "blocking": True,
                "waivable": False,
                "waiver_eligible": False,
                "execution_state": "idle",
                "conclusion": None,
                "finding_count": 0,
                "job_id": None,
                "attempt_count": 0,
                "max_attempts": 10,
                "next_retry_at": None,
                "evidence_run_id": None,
                "config_version": None,
                "completed_at": None,
                "waiver": None,
                "failure_message": None,
                "diagnostic_code": None,
                "diagnostic_message": None,
                "details_url": None,
                "last_checked_at": None,
            }
        ],
    }

    enqueued = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}"
        f"/snapshots/{snapshot_id}/checks/plugin.verify/jobs",
        headers=auth("matrix_reviewer"),
    )
    assert enqueued.status_code == 202
    assert enqueued.json()["check_id"] == "plugin.verify"
    retry_at = datetime(2026, 7, 19, 9, 30)
    queued_job = await db_session.get(ReviewJob, enqueued.json()["id"])
    assert queued_job is not None
    queued_job.attempt_count = 1
    queued_job.next_attempt_at = retry_at
    await db_session.commit()

    queued = await client.get(matrix_url, headers=auth("matrix_reviewer"))
    assert queued.status_code == 200
    assert queued.json()["checks"][0]["execution_state"] == "queued"
    assert queued.json()["checks"][0]["conclusion"] is None
    assert queued.json()["checks"][0]["job_id"] == enqueued.json()["id"]
    assert queued.json()["checks"][0]["attempt_count"] == 1
    assert queued.json()["checks"][0]["max_attempts"] == 10
    assert queued.json()["checks"][0]["next_retry_at"] == retry_at.isoformat() + "Z"


async def test_check_matrix_uses_completed_evidence_diagnostic_instead_of_guessing(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session, "diagnostic_matrix_owner", "diagnostic-matrix@example.com"
    )
    reviewer = await create_test_user(
        db_session, "diagnostic_matrix_reviewer", "diagnostic-reviewer@example.com"
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client, owner="diagnostic_matrix_owner", slug="diagnostic_matrix"
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None
    await ReviewEvidenceService().record_completed_report(
        db_session,
        snapshot=snapshot,
        report=ReviewEvidenceReport(
            source=ReviewEvidenceSource.DETERMINISTIC,
            provider="github-actions",
            external_run_id="322:1",
            commit_sha="a" * 40,
            status=ReviewEvidenceStatus.FAILED,
            config_version="neko-verifier:github-actions",
            completed_at=datetime(2026, 8, 9, 14, 8, tzinfo=UTC),
            details_url="https://github.com/alice/demo/actions/runs/322",
            diagnostic_code="workflow_not_standard",
        ),
    )

    response = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}"
        f"/snapshots/{snapshot_id}/check-matrix",
        headers=auth("diagnostic_matrix_reviewer"),
    )

    assert response.status_code == 200
    check = response.json()["checks"][0]
    assert check["conclusion"] == "failed"
    assert check["diagnostic_code"] == "workflow_not_standard"
    assert check["diagnostic_message"] == (
        "Workflow 已运行，但没有调用 N.E.K.O 标准验证器"
    )
    gate = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/approval-gate",
        headers=auth("diagnostic_matrix_reviewer"),
    )
    assert gate.status_code == 200
    blocker = gate.json()["blockers"][0]
    assert blocker == {
        "code": "required_check_failed:plugin.verify",
        "message": "Workflow 已运行，但没有调用 N.E.K.O 标准验证器",
        "count": None,
        "overrideable": False,
    }


async def test_unknown_check_cannot_be_enqueued(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "unknown_owner", "unknown-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "unknown_reviewer",
        "unknown-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="unknown_owner",
        slug="unknown_check",
    )

    response = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}"
        f"/snapshots/{snapshot_id}/checks/security.unknown/jobs",
        headers=auth("unknown_reviewer"),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "未知的审核检查：security.unknown"


async def test_rerun_keeps_the_previous_conclusion_while_the_new_job_is_queued(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "rerun_owner", "rerun-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "rerun_reviewer",
        "rerun-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="rerun_owner",
        slug="rerun_state",
    )
    await record_deterministic_review_evidence(
        db_session,
        snapshot_id,
        status=ReviewEvidenceStatus.FAILED,
        external_run_id="rerun-previous-failure",
    )
    matrix_url = (
        f"/api/v1/admin/review/submissions/{submission_id}"
        f"/snapshots/{snapshot_id}/check-matrix"
    )
    previous = await client.get(matrix_url, headers=auth("rerun_reviewer"))
    previous_row = previous.json()["checks"][0]

    enqueued = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}"
        f"/snapshots/{snapshot_id}/checks/plugin.verify/jobs",
        headers=auth("rerun_reviewer"),
    )
    assert enqueued.status_code == 202
    queued = await client.get(matrix_url, headers=auth("rerun_reviewer"))
    queued_row = queued.json()["checks"][0]

    assert queued_row["execution_state"] == "queued"
    assert queued_row["conclusion"] == "failed"
    assert queued_row["evidence_run_id"] == previous_row["evidence_run_id"]

    gate = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/approval-gate",
        headers=auth("rerun_reviewer"),
    )
    assert gate.status_code == 200
    assert gate.json()["status"] == "waiting"
    assert gate.json()["automated_check"]["state"] == "queued"
    assert [issue["code"] for issue in gate.json()["blockers"]] == [
        "required_check_pending:plugin.verify"
    ]


async def test_approval_waits_for_every_required_check_not_only_plugin_verification(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "required_owner", "required-owner@example.com")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="required_owner",
        slug="required_checks",
    )
    await record_deterministic_review_evidence(
        db_session,
        snapshot_id,
        status=ReviewEvidenceStatus.PASSED,
        external_run_id="required-ruff-passed",
    )
    submission = await SubmissionReviewService().get_submission(
        db_session, submission_id
    )
    assert submission is not None
    catalog = ReviewCheckCatalog(
        (
            ReviewCheckDefinition(
                    check_id=PLUGIN_VERIFY_CHECK_ID,
                    label="Plugin verification",
                    category="verification",
                    required=True,
                    blocking=True,
                    waivable=False,
            ),
            ReviewCheckDefinition(
                check_id="plugin.contract",
                label="N.E.K.O 插件契约",
                category="contract",
                required=True,
                blocking=True,
                waivable=False,
            ),
        )
    )
    policy = ReviewApprovalPolicy(
        matrix_service=ReviewCheckMatrixService(catalog=catalog)
    )

    gate = await policy.evaluate(db_session, submission=submission)

    assert gate.status == "waiting"
    assert gate.can_approve is False
    assert [
        (check.check_id, check.execution_state, check.conclusion)
        for check in gate.checks
    ] == [
            ("plugin.verify", "idle", "passed"),
        ("plugin.contract", "idle", None),
    ]
    assert [blocker.code for blocker in gate.blockers] == [
        "required_check_missing:plugin.contract"
    ]


async def test_newer_direct_evidence_supersedes_an_older_terminal_job(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "cli_owner", "cli-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "cli_reviewer",
        "cli-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="cli_owner",
        slug="cli_evidence",
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None
    job_service = ReviewJobService()
    queued = await job_service.enqueue(
        db_session,
        snapshot=snapshot,
        requested_by=reviewer.id,
    )
    claimed = await job_service.claim_next(
        db_session,
        worker_id="matrix-worker",
        now=datetime(2026, 7, 19, 9, 0, tzinfo=UTC),
        lease_duration=timedelta(minutes=15),
    )
    assert claimed is not None and claimed.id == queued.id and claimed.lease_token
    await job_service.complete_with_report(
        db_session,
        job_id=claimed.id,
        lease_token=claimed.lease_token,
        report=ReviewEvidenceReport(
            source=ReviewEvidenceSource.DETERMINISTIC,
            provider="market-ruff-runner",
            external_run_id="worker-passed",
            commit_sha="a" * 40,
            status=ReviewEvidenceStatus.PASSED,
            config_version="ruff-worker-policy",
            completed_at=datetime(2026, 7, 19, 9, 1, tzinfo=UTC),
        ),
        now=datetime(2026, 7, 19, 9, 2, tzinfo=UTC),
    )
    direct = await ReviewEvidenceService().record_completed_report(
        db_session,
        snapshot=snapshot,
        report=ReviewEvidenceReport(
            source=ReviewEvidenceSource.DETERMINISTIC,
            provider="market-ruff-runner",
            external_run_id="operator-cli-failed",
            commit_sha="a" * 40,
            status=ReviewEvidenceStatus.FAILED,
            config_version="ruff-cli-policy",
            completed_at=datetime(2026, 7, 19, 10, 0, tzinfo=UTC),
        ),
    )

    matrix = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}"
        f"/snapshots/{snapshot_id}/check-matrix",
        headers=auth("cli_reviewer"),
    )

    assert matrix.status_code == 200
    row = matrix.json()["checks"][0]
    assert row["execution_state"] == "idle"
    assert row["conclusion"] == "failed"
    assert row["evidence_run_id"] == direct.id
    assert row["config_version"] == "ruff-cli-policy"


async def test_newer_terminal_job_keeps_its_linked_older_evidence(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "job_owner", "job-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "job_reviewer",
        "job-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="job_owner",
        slug="job_evidence",
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None
    job_service = ReviewJobService()
    queued = await job_service.enqueue(
        db_session,
        snapshot=snapshot,
        requested_by=reviewer.id,
    )
    claimed = await job_service.claim_next(
        db_session,
        worker_id="matrix-worker",
        now=datetime(2026, 7, 19, 8, 55, tzinfo=UTC),
        lease_duration=timedelta(hours=2),
    )
    assert claimed is not None and claimed.id == queued.id and claimed.lease_token
    linked = await job_service.complete_with_report(
        db_session,
        job_id=claimed.id,
        lease_token=claimed.lease_token,
        report=ReviewEvidenceReport(
            source=ReviewEvidenceSource.DETERMINISTIC,
            provider="market-ruff-runner",
            external_run_id="linked-job-passed",
            commit_sha="a" * 40,
            status=ReviewEvidenceStatus.PASSED,
            config_version="ruff-job-policy",
            completed_at=datetime(2026, 7, 19, 9, 0, tzinfo=UTC),
        ),
        now=datetime(2026, 7, 19, 10, 0, tzinfo=UTC),
    )
    await ReviewEvidenceService().record_completed_report(
        db_session,
        snapshot=snapshot,
        report=ReviewEvidenceReport(
            source=ReviewEvidenceSource.DETERMINISTIC,
            provider="market-ruff-runner",
            external_run_id="interleaved-direct-failed",
            commit_sha="a" * 40,
            status=ReviewEvidenceStatus.FAILED,
            config_version="ruff-direct-policy",
            completed_at=datetime(2026, 7, 19, 9, 30, tzinfo=UTC),
        ),
    )

    matrix = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}"
        f"/snapshots/{snapshot_id}/check-matrix",
        headers=auth("job_reviewer"),
    )

    assert matrix.status_code == 200
    row = matrix.json()["checks"][0]
    assert row["execution_state"] == "idle"
    assert row["conclusion"] == "passed"
    assert row["evidence_run_id"] == linked.evidence_run_id
    assert row["config_version"] == "ruff-job-policy"
