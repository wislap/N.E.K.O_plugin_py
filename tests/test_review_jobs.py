from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginSubmissionSnapshot
from app.models.review_evidence import ReviewEvidenceSource, ReviewEvidenceStatus
from app.models.review_job import ReviewJobStatus
from app.services.deterministic_review_runner import ReviewTarget, RunnerError
from app.services.review_evidence_service import ReviewEvidenceReport
from app.services.review_job_service import ReviewJobService
from app.services.review_job_worker import ReviewJobWorker
from tests.conftest import create_test_user, grant_permission


pytestmark = pytest.mark.asyncio


class FakeRunner:
    def __init__(self, error: RunnerError | None = None):
        self.error = error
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
            provider="market-ruff-runner",
            external_run_id=external_run_id,
            commit_sha=target.commit_sha,
            status=ReviewEvidenceStatus.PASSED,
            config_version=(
                "ruff-0.12.4-bundle-sha256:"
                "88be4bc0498dfbf58700bbc8c83cc428e52b7f53a6b15d85d94353d37cdca995"
            ),
            completed_at=datetime(2026, 7, 19, 10, 1, tzinfo=UTC),
        )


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
    first_token = first.lease_token
    assert first_token

    unavailable = await service.claim_next(
        db_session,
        worker_id="worker-b",
        now=now + timedelta(minutes=9),
        lease_duration=timedelta(minutes=10),
    )
    assert unavailable is None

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
        await service.fail(
            db_session,
            job_id=first.id,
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
        lease_duration=timedelta(minutes=10),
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
