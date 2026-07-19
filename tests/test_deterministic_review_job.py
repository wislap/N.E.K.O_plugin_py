from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginSubmission, PluginSubmissionSnapshot
from app.models.review_evidence import ReviewEvidenceSource, ReviewEvidenceStatus
from app.services.deterministic_review_job import DeterministicReviewJob
from app.services.deterministic_review_runner import ReviewTarget
from app.services.review_evidence_service import ReviewEvidenceReport, ReviewEvidenceService


pytestmark = pytest.mark.asyncio
COMMIT = "c" * 40


class FakeRunner:
    def __init__(self):
        self.targets: list[tuple[ReviewTarget, str]] = []

    def run(self, target: ReviewTarget, *, external_run_id: str) -> ReviewEvidenceReport:
        self.targets.append((target, external_run_id))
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
            completed_at=datetime(2026, 7, 19, 8, 0, tzinfo=UTC),
        )


async def create_snapshot(db: AsyncSession) -> PluginSubmissionSnapshot:
    submission = PluginSubmission(author_id=1)
    db.add(submission)
    await db.flush()
    snapshot = PluginSubmissionSnapshot(
        submission_id=submission.id,
        revision_number=1,
        repo_url="https://github.com/Project-N-E-K-O/n.e.k.o_plugin_demo",
        resolved_commit=COMMIT,
        plugin_name="Demo",
        plugin_slug="demo",
    )
    db.add(snapshot)
    await db.flush()
    submission.current_snapshot_id = snapshot.id
    await db.commit()
    return snapshot


async def test_job_loads_the_database_snapshot_runs_the_tool_and_persists_evidence(
    db_session: AsyncSession,
):
    snapshot = await create_snapshot(db_session)
    runner = FakeRunner()

    run = await DeterministicReviewJob(runner=runner).run(
        db_session,
        submission_id=snapshot.submission_id,
        snapshot_id=snapshot.id,
        external_run_id="operator-001",
    )

    assert run.snapshot_id == snapshot.id
    assert run.status is ReviewEvidenceStatus.PASSED
    assert runner.targets == [
        (
            ReviewTarget(
                submission_id=snapshot.submission_id,
                snapshot_id=snapshot.id,
                repo_url=snapshot.repo_url,
                commit_sha=COMMIT,
            ),
            "operator-001",
        )
    ]
    stored = await ReviewEvidenceService().list_for_snapshot(db_session, snapshot.id)
    assert [item.id for item in stored] == [run.id]


async def test_job_rejects_a_snapshot_outside_the_named_submission(db_session: AsyncSession):
    snapshot = await create_snapshot(db_session)
    runner = FakeRunner()

    with pytest.raises(ValueError, match="snapshot"):
        await DeterministicReviewJob(runner=runner).run(
            db_session,
            submission_id=snapshot.submission_id + 1,
            snapshot_id=snapshot.id,
            external_run_id="operator-002",
        )

    assert runner.targets == []
