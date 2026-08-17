from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.notification import Notification
from app.models.plugin_submission import PluginSubmissionSnapshot
from app.models.review_check import PLUGIN_VERIFY_CHECK_ID, RUFF_CHECK_ID
from app.models.review_evidence import ReviewEvidenceSource, ReviewEvidenceStatus
from app.models.review_job import ReviewJob, ReviewJobStatus
from app.services.review_check_catalog import ReviewCheckCatalog, ReviewCheckDefinition
from app.services.review_check_matrix import ReviewCheckMatrixService
from app.services.review_evidence_service import (
    ReviewEvidenceReport,
    ReviewEvidenceService,
)
from app.services.review_job_service import ReviewJobService
from app.services.review_job_worker import ReviewJobWorker
from app.services.review_notification_service import ReviewNotificationService
from app.services.review_runner import (
    ReviewTarget,
    RunnerError,
    TransientRunnerError,
)
from tests.conftest import create_test_user, grant_permission

pytestmark = pytest.mark.asyncio


class FakeRunner:
    def __init__(
        self,
        error: Exception | None = None,
        status: ReviewEvidenceStatus = ReviewEvidenceStatus.PASSED,
        check_id: str = PLUGIN_VERIFY_CHECK_ID,
        retryable: bool = False,
    ):
        self.error = error
        self.status = status
        self.check_id = check_id
        self.retryable = retryable
        self.targets: list[tuple[ReviewTarget, str]] = []

    def run(
        self,
        target: ReviewTarget,
        *,
        external_run_id: str,
    ) -> ReviewEvidenceReport:
        self.targets.append((target, external_run_id))
        if self.error is not None:
            raise self.error
        return ReviewEvidenceReport(
            source=ReviewEvidenceSource.DETERMINISTIC,
            check_id=self.check_id,
            provider="market-ruff-runner",
            external_run_id=external_run_id,
            commit_sha=target.commit_sha,
            status=self.status,
            config_version=(
                "ruff-0.12.4-bundle-sha256:"
                "88be4bc0498dfbf58700bbc8c83cc428e52b7f53a6b15d85d94353d37cdca995"
            ),
            completed_at=datetime(2026, 7, 19, 10, 1, tzinfo=UTC),
            retryable=self.retryable,
        )


class FixedReportRunner:
    def __init__(self, report: ReviewEvidenceReport):
        self.report = report

    def run(
        self,
        target: ReviewTarget,
        *,
        external_run_id: str,
    ) -> ReviewEvidenceReport:
        del target, external_run_id
        return self.report


class CompletionFailingNotificationService(ReviewNotificationService):
    async def automated_check_finished(self, *_args, **_kwargs) -> None:
        raise RuntimeError("notification storage unavailable")


def auth(username: str) -> dict[str, str]:
    return {"Authorization": f"Bearer test-ory-token:{username}"}


async def create_submitted_snapshot(
    client: AsyncClient,
    *,
    owner: str,
    slug: str,
    commit_sha: str,
) -> tuple[int, int]:
    draft = await client.post(
        "/api/v1/review/submissions/drafts",
        headers=auth(owner),
        json={
            "repo_url": f"https://github.com/Project-N-E-K-O/n.e.k.o_plugin_{slug}",
            "plugin_name": "Review Job Plugin",
            "plugin_slug": slug,
            "description": "Review job orchestration test plugin.",
            "resolved_commit": commit_sha,
            "submitted_ref": "main",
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


async def test_reviewer_can_enqueue_one_active_job_for_an_immutable_snapshot(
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
        slug="job_plugin",
        commit_sha="a" * 40,
    )

    forbidden = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("job_owner"),
    )
    assert forbidden.status_code == 403

    first = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("job_reviewer"),
    )
    assert first.status_code == 202
    assert first.json()["status"] == "queued"
    assert first.json()["snapshot_id"] == snapshot_id
    assert first.json()["requested_by"] == reviewer.id

    replay = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("job_reviewer"),
    )
    assert replay.status_code == 202
    assert replay.json()["id"] == first.json()["id"]

    listed = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("job_reviewer"),
    )
    assert listed.status_code == 200
    assert [job["id"] for job in listed.json()] == [first.json()["id"]]


async def test_author_can_enqueue_or_reuse_verification_for_current_snapshot(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "author_retry_owner",
        "author-retry-owner@example.com",
    )
    await create_test_user(
        db_session,
        "author_retry_other",
        "author-retry-other@example.com",
    )
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner=owner.username,
        slug="author_retry",
        commit_sha="6" * 40,
    )
    url = (
        f"/api/v1/review/submissions/{submission_id}/snapshots/{snapshot_id}"
        "/checks/plugin.verify/jobs"
    )

    forbidden = await client.post(url, headers=auth("author_retry_other"))
    first = await client.post(url, headers=auth(owner.username))
    replay = await client.post(url, headers=auth(owner.username))

    assert forbidden.status_code == 403
    assert first.status_code == 202
    assert first.json()["commit_sha"] == "6" * 40
    assert first.json()["checks"][0]["execution_state"] == "queued"
    assert replay.status_code == 202
    assert replay.json()["checks"][0]["execution_state"] == "queued"
    jobs = await ReviewJobService().list_for_snapshot(db_session, snapshot_id)
    assert len(jobs) == 1
    assert jobs[0].requested_by == owner.id


async def test_postgresql_worker_skips_a_locked_job_and_claims_the_next_one(
    client: AsyncClient,
    db_session: AsyncSession,
):
    bind = db_session.bind
    if bind is None or bind.dialect.name != "postgresql":
        pytest.skip("requires PostgreSQL row locking")

    owner = await create_test_user(
        db_session,
        "skip_locked_owner",
        "skip-locked-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "skip_locked_reviewer",
        "skip-locked-reviewer@example.com",
    )
    _, first_snapshot_id = await create_submitted_snapshot(
        client,
        owner=owner.username,
        slug="skip_locked_first",
        commit_sha="1" * 40,
    )
    _, second_snapshot_id = await create_submitted_snapshot(
        client,
        owner=owner.username,
        slug="skip_locked_second",
        commit_sha="2" * 40,
    )
    service = ReviewJobService()
    first_snapshot = await db_session.get(
        PluginSubmissionSnapshot,
        first_snapshot_id,
    )
    second_snapshot = await db_session.get(
        PluginSubmissionSnapshot,
        second_snapshot_id,
    )
    assert first_snapshot is not None
    assert second_snapshot is not None
    first = await service.enqueue(
        db_session,
        snapshot=first_snapshot,
        requested_by=reviewer.id,
    )
    second = await service.enqueue(
        db_session,
        snapshot=second_snapshot,
        requested_by=reviewer.id,
    )

    sessions = async_sessionmaker(bind, expire_on_commit=False)
    async with sessions() as locker, sessions() as worker:
        async with locker.begin():
            await locker.execute(
                select(ReviewJob.id)
                .where(ReviewJob.id == first.id)
                .with_for_update()
            )
            await worker.execute(text("SET lock_timeout = '250ms'"))
            claimed = await service.claim_next(
                worker,
                worker_id="skip-locked-worker",
                now=datetime(2026, 8, 10, 12, 0, tzinfo=UTC),
                lease_duration=timedelta(minutes=15),
            )

    assert claimed is not None
    assert claimed.id == second.id


async def test_repeated_verification_jobs_reuse_the_same_immutable_evidence(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "evidence_reuse_owner",
        "evidence-reuse-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "evidence_reuse_reviewer",
        "evidence-reuse-reviewer@example.com",
    )
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="evidence_reuse_owner",
        slug="evidence_reuse",
        commit_sha="7" * 40,
    )
    service = ReviewJobService()
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None and snapshot.submission_id == submission_id
    report = ReviewEvidenceReport(
        source=ReviewEvidenceSource.DETERMINISTIC,
        provider="github-actions",
        external_run_id="30831352206",
        commit_sha="7" * 40,
        status=ReviewEvidenceStatus.PASSED,
        config_version="neko-verifier:a8b7752c",
        completed_at=datetime(2026, 8, 4, 0, 30, tzinfo=UTC),
        details_url="https://github.com/example/plugin/actions/runs/30831352206",
    )

    first = await service.enqueue(
        db_session,
        snapshot=snapshot,
        requested_by=reviewer.id,
    )
    first_claim = await service.claim_next(
        db_session,
        worker_id="evidence-reuse-worker",
        now=datetime(2026, 8, 4, 0, 31, tzinfo=UTC),
        lease_duration=timedelta(minutes=15),
    )
    assert first_claim is not None and first_claim.id == first.id
    assert first_claim.lease_token is not None
    first_completed = await service.complete_with_report(
        db_session,
        job_id=first_claim.id,
        lease_token=first_claim.lease_token,
        report=report,
        now=datetime(2026, 8, 4, 0, 32, tzinfo=UTC),
    )

    second = await service.enqueue(
        db_session,
        snapshot=snapshot,
        requested_by=reviewer.id,
    )
    second_claim = await service.claim_next(
        db_session,
        worker_id="evidence-reuse-worker",
        now=datetime(2026, 8, 4, 0, 33, tzinfo=UTC),
        lease_duration=timedelta(minutes=15),
    )
    assert second_claim is not None and second_claim.id == second.id
    assert second_claim.lease_token is not None
    second_completed = await service.complete_with_report(
        db_session,
        job_id=second_claim.id,
        lease_token=second_claim.lease_token,
        report=report,
        now=datetime(2026, 8, 4, 0, 34, tzinfo=UTC),
    )

    assert first_completed.status is ReviewJobStatus.COMPLETED
    assert second_completed.status is ReviewJobStatus.COMPLETED
    assert second_completed.evidence_run_id == first_completed.evidence_run_id
    evidence = await ReviewEvidenceService().list_for_snapshot(
        db_session,
        snapshot_id,
    )
    assert [run.id for run in evidence] == [first_completed.evidence_run_id]


async def test_metadata_revision_job_reuses_evidence_for_the_same_repository_target(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "metadata_evidence_owner",
        "metadata-evidence-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "metadata_evidence_reviewer",
        "metadata-evidence-reviewer@example.com",
    )
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="metadata_evidence_owner",
        slug="metadata_evidence",
        commit_sha="8" * 40,
    )
    original = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert original is not None and original.submission_id == submission_id
    metadata_revision = PluginSubmissionSnapshot(
        submission_id=submission_id,
        revision_number=original.revision_number + 1,
        repo_url=original.repo_url,
        repo_owner=original.repo_owner,
        repo_name=original.repo_name,
        submitted_ref=original.submitted_ref,
        resolved_commit=original.resolved_commit,
        commit_url=original.commit_url,
        license_name="Apache-2.0 license",
        plugin_name=original.plugin_name,
        plugin_slug=original.plugin_slug,
        description="Metadata-only description update.",
        tags=original.tags,
        snapshot_metadata=original.snapshot_metadata,
    )
    db_session.add(metadata_revision)
    await db_session.commit()
    await db_session.refresh(metadata_revision)

    legacy_report = ReviewEvidenceReport(
        source=ReviewEvidenceSource.DETERMINISTIC,
        provider="github-actions",
        external_run_id="31317947042",
        commit_sha="8" * 40,
        status=ReviewEvidenceStatus.PASSED,
        config_version="neko-verifier:a8b7752c",
        completed_at=datetime(2026, 8, 9, 12, 30, tzinfo=UTC),
        details_url="https://github.com/example/plugin/actions/runs/31317947042",
    )
    attempt_report = ReviewEvidenceReport(
        source=legacy_report.source,
        provider=legacy_report.provider,
        external_run_id="31317947042:1",
        commit_sha=legacy_report.commit_sha,
        status=legacy_report.status,
        config_version=legacy_report.config_version,
        completed_at=legacy_report.completed_at,
        details_url=legacy_report.details_url,
    )
    service = ReviewJobService()

    first = await service.enqueue(
        db_session,
        snapshot=original,
        requested_by=reviewer.id,
    )
    first_claim = await service.claim_next(
        db_session,
        worker_id="metadata-evidence-worker",
        now=datetime(2026, 8, 9, 12, 31, tzinfo=UTC),
        lease_duration=timedelta(minutes=15),
    )
    assert first_claim is not None and first_claim.id == first.id
    assert first_claim.lease_token is not None
    first_completed = await service.complete_with_report(
        db_session,
        job_id=first_claim.id,
        lease_token=first_claim.lease_token,
        report=legacy_report,
        now=datetime(2026, 8, 9, 12, 32, tzinfo=UTC),
    )

    second = await service.enqueue(
        db_session,
        snapshot=metadata_revision,
        requested_by=reviewer.id,
    )
    second_claim = await service.claim_next(
        db_session,
        worker_id="metadata-evidence-worker",
        now=datetime(2026, 8, 9, 12, 33, tzinfo=UTC),
        lease_duration=timedelta(minutes=15),
    )
    assert second_claim is not None and second_claim.id == second.id
    assert second_claim.lease_token is not None
    second_completed = await service.complete_with_report(
        db_session,
        job_id=second_claim.id,
        lease_token=second_claim.lease_token,
        report=attempt_report,
        now=datetime(2026, 8, 9, 12, 34, tzinfo=UTC),
    )

    assert first_completed.status is ReviewJobStatus.COMPLETED
    assert second_completed.status is ReviewJobStatus.COMPLETED
    assert second_completed.evidence_run_id == first_completed.evidence_run_id


async def test_worker_marks_a_job_failed_when_result_persistence_fails(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "persistence_failure_owner",
        "persistence-failure-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "persistence_failure_reviewer",
        "persistence-failure-reviewer@example.com",
    )
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="persistence_failure_owner",
        slug="persistence_failure",
        commit_sha="9" * 40,
    )
    snapshot = await db_session.get(PluginSubmissionSnapshot, snapshot_id)
    assert snapshot is not None
    job_service = ReviewJobService(
        notification_service=CompletionFailingNotificationService()
    )
    queued = await job_service.enqueue(
        db_session,
        snapshot=snapshot,
        requested_by=reviewer.id,
    )

    resolved = await ReviewJobWorker(
        runner=FakeRunner(),
        job_service=job_service,
        clock=lambda: datetime(2026, 8, 4, 0, 45, tzinfo=UTC),
    ).run_once(db_session, worker_id="persistence-failure-worker")

    assert resolved is not None and resolved.id == queued.id
    assert resolved.status is ReviewJobStatus.FAILED
    assert resolved.diagnostic_code == "review_persistence_failed"
    assert resolved.evidence_run_id is None
    matrix = await ReviewCheckMatrixService().evaluate(
        db_session,
        snapshot=snapshot,
    )
    assert matrix.checks[0].diagnostic_message == (
        "Market 保存验证结果失败，请稍后重新读取"
    )


async def test_worker_reports_external_evidence_identity_conflicts_separately(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "evidence_conflict_owner",
        "evidence-conflict-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "evidence_conflict_reviewer",
        "evidence-conflict-reviewer@example.com",
    )
    commit_sha = "2" * 40
    _, first_snapshot_id = await create_submitted_snapshot(
        client,
        owner="evidence_conflict_owner",
        slug="evidence_conflict_first",
        commit_sha=commit_sha,
    )
    _, second_snapshot_id = await create_submitted_snapshot(
        client,
        owner="evidence_conflict_owner",
        slug="evidence_conflict_second",
        commit_sha=commit_sha,
    )
    first = await db_session.get(PluginSubmissionSnapshot, first_snapshot_id)
    second = await db_session.get(PluginSubmissionSnapshot, second_snapshot_id)
    assert first is not None and second is not None
    report = ReviewEvidenceReport(
        source=ReviewEvidenceSource.DETERMINISTIC,
        provider="github-actions",
        external_run_id="shared-run:1",
        commit_sha=commit_sha,
        status=ReviewEvidenceStatus.PASSED,
        config_version="neko-verifier:a8b7752c",
        completed_at=datetime(2026, 8, 9, 13, 0, tzinfo=UTC),
        details_url="https://github.com/example/plugin/actions/runs/shared-run",
    )
    await ReviewEvidenceService().record_completed_report(
        db_session,
        snapshot=first,
        report=report,
    )
    queued = await ReviewJobService().enqueue(
        db_session,
        snapshot=second,
        requested_by=reviewer.id,
    )

    resolved = await ReviewJobWorker(
        runner=FixedReportRunner(report),
        clock=lambda: datetime(2026, 8, 9, 13, 1, tzinfo=UTC),
    ).run_once(db_session, worker_id="evidence-conflict-worker")

    assert resolved is not None and resolved.id == queued.id
    assert resolved.status is ReviewJobStatus.FAILED
    assert resolved.diagnostic_code == "review_evidence_conflict"
    matrix = await ReviewCheckMatrixService().evaluate(
        db_session,
        snapshot=second,
    )
    assert matrix.checks[0].diagnostic_message == (
        "审核证据身份冲突，Market 已拒绝保存，请联系维护者"
    )


async def test_final_check_failure_notifies_author_and_infrastructure_failure_notifies_assigned_reviewer(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "job_notice_owner",
        "job-notice-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "job_notice_reviewer",
        "job-notice-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="job_notice_owner",
        slug="job_notice",
        commit_sha="8" * 40,
    )
    started = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/start",
        headers=auth("job_notice_reviewer"),
        json={"note": "负责本次审核"},
    )
    assert started.status_code == 200
    queued = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("job_notice_reviewer"),
    )
    assert queued.status_code == 202

    service = ReviewJobService()
    now = datetime(2026, 7, 28, 9, 0, tzinfo=UTC)
    job = await service.claim_next(
        db_session,
        worker_id="notice-worker",
        now=now,
        lease_duration=timedelta(minutes=10),
    )
    assert job is not None and job.lease_token is not None
    report = FakeRunner(status=ReviewEvidenceStatus.FAILED).run(
        ReviewTarget(
            submission_id=submission_id,
            snapshot_id=snapshot_id,
            repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_job_notice",
            commit_sha="8" * 40,
        ),
        external_run_id=f"review-job-{job.id}-attempt-1-{job.lease_token[:12]}",
    )
    await service.complete_with_report(
        db_session,
        job_id=job.id,
        lease_token=job.lease_token,
        report=report,
        now=now + timedelta(minutes=1),
    )

    replay = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("job_notice_reviewer"),
    )
    assert replay.status_code == 202
    failed_job = await service.claim_next(
        db_session,
        worker_id="notice-worker",
        now=now + timedelta(minutes=2),
        lease_duration=timedelta(minutes=10),
    )
    assert failed_job is not None and failed_job.lease_token is not None
    await service.fail(
        db_session,
        job_id=failed_job.id,
        lease_token=failed_job.lease_token,
        message="runner infrastructure unavailable",
        now=now + timedelta(minutes=3),
    )
    passed_enqueue = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("job_notice_reviewer"),
    )
    assert passed_enqueue.status_code == 202
    passed_job = await service.claim_next(
        db_session,
        worker_id="notice-worker",
        now=now + timedelta(minutes=4),
        lease_duration=timedelta(minutes=10),
    )
    assert passed_job is not None and passed_job.lease_token is not None
    passed_report = FakeRunner(status=ReviewEvidenceStatus.PASSED).run(
        ReviewTarget(
            submission_id=submission_id,
            snapshot_id=snapshot_id,
            repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_job_notice",
            commit_sha="8" * 40,
        ),
        external_run_id=(
            f"review-job-{passed_job.id}-attempt-1-"
            f"{passed_job.lease_token[:12]}"
        ),
    )
    await service.complete_with_report(
        db_session,
        job_id=passed_job.id,
        lease_token=passed_job.lease_token,
        report=passed_report,
        now=now + timedelta(minutes=5),
    )

    owner_titles = list(
        (
            await db_session.scalars(
                select(Notification.title).where(Notification.user_id == owner.id)
            )
        ).all()
    )
    reviewer_titles = list(
        (
            await db_session.scalars(
                select(Notification.title).where(Notification.user_id == reviewer.id)
            )
        ).all()
    )
    assert "插件自动检查未通过" in owner_titles
    assert "插件自动检查运行失败" in reviewer_titles
    assert "插件自动检查已通过" in reviewer_titles
    assert "插件自动检查运行失败" not in owner_titles
    assert "插件自动检查已通过" not in owner_titles


async def test_verification_contract_failure_informs_author_and_assigned_reviewer(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(
        db_session,
        "contract_notice_owner",
        "contract-notice@example.com",
    )
    submission_id, _ = await create_submitted_snapshot(
        client,
        owner=owner.username,
        slug="contract_notice",
        commit_sha="6" * 40,
    )
    reviewer = await create_test_user(
        db_session,
        "contract_notice_reviewer",
        "contract-notice-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    started = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/start",
        headers=auth(reviewer.username),
        json={"note": "Take responsibility for this review."},
    )
    assert started.status_code == 200

    await ReviewNotificationService().automated_check_finished(
        db_session,
        submission_id=submission_id,
        evidence_run_id=99,
        check_id=PLUGIN_VERIFY_CHECK_ID,
        status=ReviewEvidenceStatus.FAILED,
        diagnostic_code="workflow_not_standard",
    )
    await db_session.commit()

    author_notification = await db_session.scalar(
        select(Notification).where(
            Notification.user_id == owner.id,
            Notification.title == "自动检查配置需要更新",
        )
    )
    reviewer_notification = await db_session.scalar(
        select(Notification).where(
            Notification.user_id == reviewer.id,
            Notification.title == "自动检查配置需要审核员处理",
        )
    )
    assert author_notification is not None
    assert author_notification.title == "自动检查配置需要更新"
    assert author_notification.content == (
        "当前自动检查方式不能用于插件审核。管理员会协助处理；"
        "你暂时不用修改代码或重复提交。"
    )
    assert author_notification.target_url == (
        f"/my/plugins?submission={submission_id}&section=checks"
    )
    assert reviewer_notification is not None
    assert reviewer_notification.content == (
        "你负责的投稿出现了自动检查配置或证据问题，请在审核工作区查看。"
    )
    assert reviewer_notification.target_url == (
        f"/admin/review/workspace?submission={submission_id}"
    )


async def test_expired_job_lease_can_be_reclaimed_without_accepting_stale_results(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "lease_owner", "lease-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "lease_reviewer",
        "lease-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="lease_owner",
        slug="lease_plugin",
        commit_sha="b" * 40,
    )
    queued = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("lease_reviewer"),
    )
    assert queued.status_code == 202

    service = ReviewJobService()
    now = datetime(2026, 7, 19, 9, 0, tzinfo=UTC)
    first = await service.claim_next(
        db_session,
        worker_id="worker-a",
        now=now,
        lease_duration=timedelta(minutes=10),
    )
    assert first is not None
    assert first.id == queued.json()["id"]
    assert first.status is ReviewJobStatus.RUNNING
    assert first.attempt_count == 1
    assert first.lease_owner == "worker-a"
    first_id = first.id
    first_token = first.lease_token
    assert first_token

    unavailable = await service.claim_next(
        db_session,
        worker_id="worker-b",
        now=now + timedelta(minutes=9),
        lease_duration=timedelta(minutes=10),
    )
    assert unavailable is None

    stale_report = FakeRunner().run(
        ReviewTarget(
            submission_id=submission_id,
            snapshot_id=snapshot_id,
            repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_lease_plugin",
            commit_sha="b" * 40,
        ),
        external_run_id=f"review-job-{first_id}-attempt-1-{first_token[:12]}",
    )
    with pytest.raises(ValueError, match="lease"):
        await service.complete_with_report(
            db_session,
            job_id=first_id,
            lease_token=first_token,
            report=stale_report,
            now=now + timedelta(minutes=10),
        )
    assert await ReviewEvidenceService().list_for_snapshot(db_session, snapshot_id) == []

    reclaimed = await service.claim_next(
        db_session,
        worker_id="worker-b",
        now=now + timedelta(minutes=11),
        lease_duration=timedelta(minutes=10),
    )
    assert reclaimed is not None
    assert reclaimed.id == first.id
    assert reclaimed.attempt_count == 2
    assert reclaimed.lease_owner == "worker-b"
    assert reclaimed.lease_token != first_token
    reclaimed_id = reclaimed.id
    reclaimed_token = reclaimed.lease_token

    with pytest.raises(ValueError, match="lease"):
        await service.complete_with_report(
            db_session,
            job_id=first_id,
            lease_token=first_token,
            report=stale_report,
            now=now + timedelta(minutes=12),
        )
    assert await ReviewEvidenceService().list_for_snapshot(db_session, snapshot_id) == []

    with pytest.raises(ValueError, match="lease"):
        await service.fail(
            db_session,
            job_id=first_id,
            lease_token=first_token,
            message="stale worker result",
            now=now + timedelta(minutes=12),
        )

    failed = await service.fail(
        db_session,
        job_id=reclaimed_id,
        lease_token=reclaimed_token,
        message="runner unavailable",
        now=now + timedelta(minutes=12),
    )
    assert failed.status is ReviewJobStatus.FAILED
    assert failed.failure_message == "runner unavailable"


async def test_expired_lease_is_terminalized_at_the_attempt_limit(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "exhausted_owner", "exhausted-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "exhausted_reviewer",
        "exhausted-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="exhausted_owner",
        slug="exhausted_lease",
        commit_sha="4" * 40,
    )
    started = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/start",
        headers=auth("exhausted_reviewer"),
        json={},
    )
    assert started.status_code == 200
    now = datetime(2026, 7, 19, 9, 0, tzinfo=UTC)
    job = ReviewJob(
        snapshot_id=snapshot_id,
        requested_by=reviewer.id,
        status=ReviewJobStatus.RUNNING,
        attempt_count=3,
        lease_token="exhausted-lease-token",
        lease_owner="lost-worker",
        lease_expires_at=now.replace(tzinfo=None) - timedelta(seconds=1),
    )
    db_session.add(job)
    await db_session.commit()
    job_id = job.id

    claimed = await ReviewJobService().claim_next(
        db_session,
        worker_id="replacement-worker",
        now=now,
        lease_duration=timedelta(minutes=15),
        max_attempts=3,
    )

    assert claimed is None
    exhausted = await db_session.get(ReviewJob, job_id)
    assert exhausted is not None
    await db_session.refresh(exhausted)
    assert exhausted.status is ReviewJobStatus.FAILED
    assert exhausted.completed_at == now.replace(tzinfo=None)
    assert exhausted.lease_token is None
    reviewer_titles = list(
        (
            await db_session.scalars(
                select(Notification.title).where(Notification.user_id == reviewer.id)
            )
        ).all()
    )
    assert "插件自动检查运行失败" in reviewer_titles


async def test_worker_completes_the_queued_job_and_links_immutable_evidence(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "worker_owner", "worker-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "worker_reviewer",
        "worker-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    commit_sha = "c" * 40
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="worker_owner",
        slug="worker_plugin",
        commit_sha=commit_sha,
    )
    queued = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("worker_reviewer"),
    )
    assert queued.status_code == 202

    runner = FakeRunner()
    worker = ReviewJobWorker(
        runner=runner,
        clock=lambda: datetime(2026, 7, 19, 10, 0, tzinfo=UTC),
        lease_duration=timedelta(minutes=15),
    )
    completed = await worker.run_once(db_session, worker_id="worker-a")
    assert completed is not None
    assert completed.id == queued.json()["id"]
    assert completed.status is ReviewJobStatus.COMPLETED
    assert completed.evidence_run_id is not None
    assert completed.lease_token is None

    assert len(runner.targets) == 1
    target, external_run_id = runner.targets[0]
    assert target.snapshot_id == snapshot_id
    assert target.commit_sha == commit_sha
    assert external_run_id.startswith(f"review-job-{completed.id}-attempt-1-")

    evidence = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/evidence",
        headers=auth("worker_reviewer"),
    )
    assert evidence.status_code == 200
    assert [run["id"] for run in evidence.json()["runs"]] == [
        completed.evidence_run_id
    ]

    idle = await worker.run_once(db_session, worker_id="worker-a")
    assert idle is None


async def test_worker_discards_a_report_when_its_lease_expires_during_execution(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "slow_owner", "slow-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "slow_reviewer",
        "slow-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="slow_owner",
        slug="slow_plugin",
        commit_sha="f" * 40,
    )
    queued = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("slow_reviewer"),
    )
    assert queued.status_code == 202

    timestamps = iter(
        (
            datetime(2026, 7, 19, 10, 0, tzinfo=UTC),
            datetime(2026, 7, 19, 10, 16, tzinfo=UTC),
        )
    )
    worker = ReviewJobWorker(runner=FakeRunner(), clock=lambda: next(timestamps))

    assert await worker.run_once(db_session, worker_id="worker-slow") is None
    assert await ReviewEvidenceService().list_for_snapshot(db_session, snapshot_id) == []
    expired = await db_session.get(ReviewJob, queued.json()["id"])
    assert expired is not None
    await db_session.refresh(expired)
    assert expired.status is ReviewJobStatus.RUNNING

    reclaimed = await ReviewJobService().claim_next(
        db_session,
        worker_id="worker-replacement",
        now=datetime(2026, 7, 19, 10, 16, tzinfo=UTC),
        lease_duration=timedelta(minutes=15),
    )
    assert reclaimed is not None
    assert reclaimed.attempt_count == 2


async def test_worker_marks_runner_refusal_failed_without_forging_evidence(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "failure_owner", "failure-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "failure_reviewer",
        "failure-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="failure_owner",
        slug="failure_plugin",
        commit_sha="d" * 40,
    )
    queued = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("failure_reviewer"),
    )
    assert queued.status_code == 202

    worker = ReviewJobWorker(
        runner=FakeRunner(RunnerError("repository metadata rejected")),
        clock=lambda: datetime(2026, 7, 19, 11, 0, tzinfo=UTC),
    )
    failed = await worker.run_once(db_session, worker_id="worker-failure")
    assert failed is not None
    assert failed.status is ReviewJobStatus.FAILED
    assert failed.evidence_run_id is None
    assert failed.failure_message == "RunnerError: repository metadata rejected"

    evidence = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/evidence",
        headers=auth("failure_reviewer"),
    )
    assert evidence.status_code == 200
    assert evidence.json()["runs"] == []


async def test_worker_marks_local_process_start_failure_without_exiting_daemon(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "process_owner",
        "process-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "process_reviewer",
        "process-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="process_owner",
        slug="process_plugin",
        commit_sha="9" * 40,
    )
    queued = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("process_reviewer"),
    )
    assert queued.status_code == 202

    worker = ReviewJobWorker(
        runner=FakeRunner(OSError("git executable is unavailable")),
        clock=lambda: datetime(2026, 7, 19, 11, 30, tzinfo=UTC),
    )
    failed = await worker.run_once(db_session, worker_id="worker-process-error")
    assert failed is not None
    assert failed.status is ReviewJobStatus.FAILED
    assert failed.failure_message == "OSError: git executable is unavailable"

    assert await worker.run_once(db_session, worker_id="worker-process-error") is None


async def test_worker_retries_a_transient_runner_failure_after_a_finite_delay(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "retry_owner", "retry-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "retry_reviewer",
        "retry-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="retry_owner",
        slug="retry_plugin",
        commit_sha="1" * 40,
    )
    job = ReviewJob(
        snapshot_id=snapshot_id,
        requested_by=reviewer.id,
        status=ReviewJobStatus.QUEUED,
    )
    db_session.add(job)
    await db_session.commit()

    now = datetime(2026, 7, 19, 11, 45, tzinfo=UTC)
    runner = FakeRunner(TransientRunnerError("GitHub temporarily unavailable"))
    worker = ReviewJobWorker(
        runner=runner,
        clock=lambda: now,
        max_attempts=3,
        retry_delay=timedelta(seconds=30),
    )

    retrying = await worker.run_once(db_session, worker_id="worker-retry")

    assert retrying is not None
    assert retrying.status is ReviewJobStatus.QUEUED
    assert retrying.attempt_count == 1
    assert retrying.next_attempt_at == now.replace(tzinfo=None) + timedelta(seconds=30)
    assert retrying.failure_message == "TransientRunnerError: GitHub temporarily unavailable"
    assert await worker.run_once(db_session, worker_id="worker-retry") is None
    assert await ReviewEvidenceService().list_for_snapshot(db_session, snapshot_id) == []
    second_attempt = await ReviewJobService().claim_next(
        db_session,
        worker_id="worker-retry-second",
        now=now + timedelta(seconds=31),
        lease_duration=timedelta(minutes=15),
        max_attempts=3,
    )
    assert second_attempt is not None
    assert second_attempt.id == retrying.id
    assert second_attempt.attempt_count == 2
    assert second_attempt.next_attempt_at is None


async def test_worker_uses_provider_retry_time_and_persists_safe_diagnostics(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "rate_owner", "rate-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "rate_reviewer",
        "rate-reviewer@example.com",
    )
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="rate_owner",
        slug="rate_plugin",
        commit_sha="9" * 40,
    )
    db_session.add(
        ReviewJob(
            snapshot_id=snapshot_id,
            requested_by=reviewer.id,
            status=ReviewJobStatus.QUEUED,
        )
    )
    await db_session.commit()

    now = datetime(2026, 8, 2, 15, 0, tzinfo=UTC)
    retry_at = datetime(2026, 8, 2, 16, 0, tzinfo=UTC)
    worker = ReviewJobWorker(
        runner=FakeRunner(
            TransientRunnerError(
                "GitHub API 请求额度已用尽",
                diagnostic_code="github_rate_limited",
                details_url="https://github.com/alice/demo/actions/runs/777",
                retry_at=retry_at,
            )
        ),
        clock=lambda: now,
        retry_delay=timedelta(seconds=60),
    )

    retrying = await worker.run_once(db_session, worker_id="rate-limit-worker")

    assert retrying is not None
    assert retrying.status is ReviewJobStatus.QUEUED
    assert retrying.next_attempt_at == retry_at.replace(tzinfo=None)
    assert retrying.diagnostic_code == "github_rate_limited"
    assert retrying.details_url == "https://github.com/alice/demo/actions/runs/777"


async def test_worker_stops_retrying_after_the_configured_attempt_limit(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "retry_limit_owner",
        "retry-limit-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "retry_limit_reviewer",
        "retry-limit-reviewer@example.com",
    )
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="retry_limit_owner",
        slug="retry_limit_plugin",
        commit_sha="2" * 40,
    )
    job = ReviewJob(
        snapshot_id=snapshot_id,
        requested_by=reviewer.id,
        status=ReviewJobStatus.QUEUED,
    )
    db_session.add(job)
    await db_session.commit()

    times = iter(
        (
            datetime(2026, 7, 19, 12, 0, tzinfo=UTC),
            datetime(2026, 7, 19, 12, 0, 1, tzinfo=UTC),
        )
    )
    worker = ReviewJobWorker(
        runner=FakeRunner(TransientRunnerError("Docker daemon temporarily busy")),
        clock=lambda: next(times),
        max_attempts=1,
        retry_delay=timedelta(seconds=30),
    )

    failed = await worker.run_once(db_session, worker_id="worker-retry-limit")

    assert failed is not None
    assert failed.status is ReviewJobStatus.FAILED
    assert failed.attempt_count == 1
    assert failed.next_attempt_at is None
    assert failed.evidence_run_id is None


async def test_worker_uses_a_short_finite_poll_window_for_missing_workflow_run(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "workflow_poll_owner",
        "workflow-poll-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "workflow_poll_reviewer",
        "workflow-poll-reviewer@example.com",
    )
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="workflow_poll_owner",
        slug="workflow_poll_plugin",
        commit_sha="7" * 40,
    )
    db_session.add(
        ReviewJob(
            snapshot_id=snapshot_id,
            requested_by=reviewer.id,
            status=ReviewJobStatus.QUEUED,
        )
    )
    await db_session.commit()

    now = datetime(2026, 8, 3, 10, 0, tzinfo=UTC)
    worker = ReviewJobWorker(
        runner=FakeRunner(
            TransientRunnerError(
                "workflow has not run for this commit",
                diagnostic_code="workflow_not_run",
            )
        ),
        clock=lambda: now,
        max_attempts=10,
        retry_delay=timedelta(seconds=60),
        workflow_discovery_max_attempts=3,
        workflow_discovery_retry_delay=timedelta(0),
    )

    first = await worker.run_once(db_session, worker_id="workflow-poll-1")
    first_status = first.status if first is not None else None
    second = await worker.run_once(db_session, worker_id="workflow-poll-2")
    second_status = second.status if second is not None else None
    third = await worker.run_once(db_session, worker_id="workflow-poll-3")

    assert first_status is ReviewJobStatus.QUEUED
    assert second_status is ReviewJobStatus.QUEUED
    assert third is not None and third.status is ReviewJobStatus.FAILED
    assert third.attempt_count == 3
    assert third.diagnostic_code == "workflow_not_run"
    matrix = await client.get(
        f"/api/v1/review/submissions/{submission_id}"
        f"/snapshots/{snapshot_id}/check-matrix",
        headers=auth("workflow_poll_owner"),
    )
    assert matrix.status_code == 200
    assert matrix.json()["checks"][0]["max_attempts"] == 3


async def test_worker_completes_with_error_evidence_after_runner_started(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "error_owner", "error-owner@example.com")
    reviewer = await create_test_user(
        db_session,
        "error_reviewer",
        "error-reviewer@example.com",
    )
    await grant_permission(db_session, reviewer, "plugin:review")
    submission_id, snapshot_id = await create_submitted_snapshot(
        client,
        owner="error_owner",
        slug="error_plugin",
        commit_sha="e" * 40,
    )
    queued = await client.post(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
        headers=auth("error_reviewer"),
    )
    assert queued.status_code == 202

    worker = ReviewJobWorker(
        runner=FakeRunner(status=ReviewEvidenceStatus.ERROR),
        clock=lambda: datetime(2026, 7, 19, 12, 0, tzinfo=UTC),
    )
    completed = await worker.run_once(db_session, worker_id="worker-error")
    assert completed is not None
    assert completed.status is ReviewJobStatus.COMPLETED
    assert completed.failure_message is None

    evidence = await client.get(
        f"/api/v1/admin/review/submissions/{submission_id}/snapshots/{snapshot_id}/evidence",
        headers=auth("error_reviewer"),
    )
    assert evidence.status_code == 200
    assert [run["status"] for run in evidence.json()["runs"]] == ["error"]


async def test_worker_does_not_persist_an_intermediate_retryable_error_report(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "report_retry_owner",
        "report-retry-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "report_retry_reviewer",
        "report-retry-reviewer@example.com",
    )
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="report_retry_owner",
        slug="report_retry_plugin",
        commit_sha="3" * 40,
    )
    db_session.add(
        ReviewJob(
            snapshot_id=snapshot_id,
            requested_by=reviewer.id,
            status=ReviewJobStatus.QUEUED,
        )
    )
    await db_session.commit()

    retrying = await ReviewJobWorker(
        runner=FakeRunner(
            status=ReviewEvidenceStatus.ERROR,
            retryable=True,
        ),
        clock=lambda: datetime(2026, 7, 19, 12, 15, tzinfo=UTC),
        max_attempts=3,
        retry_delay=timedelta(seconds=30),
    ).run_once(db_session, worker_id="worker-report-retry")

    assert retrying is not None
    assert retrying.status is ReviewJobStatus.QUEUED
    assert retrying.attempt_count == 1
    assert retrying.evidence_run_id is None
    assert await ReviewEvidenceService().list_for_snapshot(db_session, snapshot_id) == []


async def test_worker_does_not_claim_an_unsupported_check(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "unsupported_owner",
        "unsupported-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "unsupported_reviewer",
        "unsupported-reviewer@example.com",
    )
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="unsupported_owner",
        slug="unsupported_check",
        commit_sha="7" * 40,
    )
    job = ReviewJob(
        snapshot_id=snapshot_id,
        requested_by=reviewer.id,
        check_id="plugin.contract",
        status=ReviewJobStatus.QUEUED,
    )
    db_session.add(job)
    await db_session.commit()

    runner = FakeRunner()
    worker = ReviewJobWorker(
        runner=runner,
        clock=lambda: datetime(2026, 7, 19, 12, 30, tzinfo=UTC),
    )
    claimed = await worker.run_once(db_session, worker_id="github-action-worker")

    assert claimed is None
    await db_session.refresh(job)
    assert job.status is ReviewJobStatus.QUEUED
    assert job.attempt_count == 0
    assert runner.targets == []


async def test_worker_dispatches_a_supported_check_to_its_registered_runner(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "dispatch_owner",
        "dispatch-owner@example.com",
    )
    reviewer = await create_test_user(
        db_session,
        "dispatch_reviewer",
        "dispatch-reviewer@example.com",
    )
    _, snapshot_id = await create_submitted_snapshot(
        client,
        owner="dispatch_owner",
        slug="dispatch_check",
        commit_sha="8" * 40,
    )
    job = ReviewJob(
        snapshot_id=snapshot_id,
        requested_by=reviewer.id,
        check_id="plugin.contract",
        status=ReviewJobStatus.QUEUED,
    )
    db_session.add(job)
    await db_session.commit()
    runner = FakeRunner(check_id="plugin.contract")
    catalog = ReviewCheckCatalog(
        (
            ReviewCheckDefinition(
                check_id=RUFF_CHECK_ID,
                label="Python / Ruff",
                category="quality",
                required=True,
                blocking=True,
                waivable=True,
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
    job_service = ReviewJobService(
        evidence_service=ReviewEvidenceService(catalog=catalog)
    )

    completed = await ReviewJobWorker(
        runners={"plugin.contract": runner},
        job_service=job_service,
        clock=lambda: datetime(2026, 7, 19, 12, 45, tzinfo=UTC),
    ).run_once(db_session, worker_id="dispatcher-worker")

    assert completed is not None
    assert completed.status is ReviewJobStatus.COMPLETED
    assert completed.evidence_run_id is not None
    assert len(runner.targets) == 1


async def test_worker_rejects_a_lease_shorter_than_the_runner_time_budget():
    with pytest.raises(ValueError, match="at least 15 minutes"):
        ReviewJobWorker(
            runner=FakeRunner(),
            lease_duration=timedelta(seconds=899),
        )
