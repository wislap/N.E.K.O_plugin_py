from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginSubmissionSnapshot
from app.models.review_job import ReviewJob
from app.services.deterministic_review_job import (
    CompletedReportRunner,
    DeterministicReviewJob,
)
from app.services.deterministic_review_runner import RunnerError
from app.services.review_job_service import ReviewJobService, review_job_service


class ReviewJobWorker:
    """Claim and execute deterministic review jobs outside the Market web process."""

    def __init__(
        self,
        *,
        runner: CompletedReportRunner,
        job_service: ReviewJobService = review_job_service,
        clock: Callable[[], datetime] | None = None,
        lease_duration: timedelta = timedelta(minutes=10),
    ):
        if lease_duration <= timedelta(0):
            raise ValueError("review worker lease duration must be positive")
        self.runner = runner
        self.job_service = job_service
        self.clock = clock or (lambda: datetime.now(UTC))
        self.lease_duration = lease_duration

    async def run_once(
        self,
        db: AsyncSession,
        *,
        worker_id: str,
    ) -> ReviewJob | None:
        job = await self.job_service.claim_next(
            db,
            worker_id=worker_id,
            now=self.clock(),
            lease_duration=self.lease_duration,
        )
        if job is None:
            return None

        job_id = job.id
        attempt_count = job.attempt_count
        lease_token = job.lease_token
        if lease_token is None:
            raise RuntimeError("claimed review job did not receive a lease token")
        snapshot = await db.get(PluginSubmissionSnapshot, job.snapshot_id)
        if snapshot is None:
            return await self.job_service.fail(
                db,
                job_id=job_id,
                lease_token=lease_token,
                message="submission snapshot no longer exists",
                now=self.clock(),
            )

        external_run_id = (
            f"review-job-{job_id}-attempt-{attempt_count}-{lease_token[:12]}"
        )
        try:
            evidence = await DeterministicReviewJob(runner=self.runner).run(
                db,
                submission_id=snapshot.submission_id,
                snapshot_id=snapshot.id,
                external_run_id=external_run_id,
            )
        except (RunnerError, ValueError) as error:
            message = f"{type(error).__name__}: {error}"[:2000]
            return await self.job_service.fail(
                db,
                job_id=job_id,
                lease_token=lease_token,
                message=message,
                now=self.clock(),
            )

        return await self.job_service.complete(
            db,
            job_id=job_id,
            lease_token=lease_token,
            evidence_run_id=evidence.id,
            now=self.clock(),
        )

