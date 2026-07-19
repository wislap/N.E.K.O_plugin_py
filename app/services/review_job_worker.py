import asyncio
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginSubmissionSnapshot
from app.models.review_check import RUFF_CHECK_ID
from app.models.review_job import ReviewJob
from app.services.deterministic_review_job import CompletedReportRunner
from app.services.deterministic_review_runner import ReviewTarget, RunnerError
from app.services.review_job_service import (
    ReviewJobLeaseLost,
    ReviewJobService,
    review_job_service,
)


MIN_REVIEW_JOB_LEASE = timedelta(minutes=15)


class ReviewJobWorker:
    """Claim and execute deterministic review jobs outside the Market web process."""

    def __init__(
        self,
        *,
        runner: CompletedReportRunner | None = None,
        runners: Mapping[str, CompletedReportRunner] | None = None,
        job_service: ReviewJobService = review_job_service,
        clock: Callable[[], datetime] | None = None,
        lease_duration: timedelta = MIN_REVIEW_JOB_LEASE,
    ):
        if lease_duration < MIN_REVIEW_JOB_LEASE:
            raise ValueError("review worker lease duration must be at least 15 minutes")
        if (runner is None) == (runners is None):
            raise ValueError("configure either the Ruff runner or an explicit runner map")
        if runners is not None:
            self.runners = dict(runners)
        else:
            assert runner is not None
            self.runners = {RUFF_CHECK_ID: runner}
        self.job_service = job_service
        self.clock = clock or (lambda: datetime.now(UTC))
        self.lease_duration = lease_duration
        self.current_job_id: int | None = None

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

        self.current_job_id = job.id
        try:
            return await self._execute_claimed_job(db, job=job)
        finally:
            self.current_job_id = None

    async def _execute_claimed_job(
        self,
        db: AsyncSession,
        *,
        job: ReviewJob,
    ) -> ReviewJob | None:
        job_id = job.id
        attempt_count = job.attempt_count
        lease_token = job.lease_token
        if lease_token is None:
            raise RuntimeError("claimed review job did not receive a lease token")
        runner = self.runners.get(job.check_id)
        if runner is None:
            try:
                return await self.job_service.fail(
                    db,
                    job_id=job_id,
                    lease_token=lease_token,
                    message=f"unsupported review check runner: {job.check_id}",
                    now=self.clock(),
                )
            except ReviewJobLeaseLost:
                return None
        snapshot = await db.get(PluginSubmissionSnapshot, job.snapshot_id)
        if snapshot is None:
            try:
                return await self.job_service.fail(
                    db,
                    job_id=job_id,
                    lease_token=lease_token,
                    message="submission snapshot no longer exists",
                    now=self.clock(),
                )
            except ReviewJobLeaseLost:
                return None

        external_run_id = (
            f"review-job-{job_id}-attempt-{attempt_count}-{lease_token[:12]}"
        )
        try:
            if not snapshot.resolved_commit:
                raise ValueError("submission snapshot has no immutable commit")
            target = ReviewTarget(
                submission_id=snapshot.submission_id,
                snapshot_id=snapshot.id,
                repo_url=snapshot.repo_url,
                commit_sha=snapshot.resolved_commit,
            )
            report = await asyncio.to_thread(
                runner.run,
                target,
                external_run_id=external_run_id,
            )
        except (OSError, RunnerError, ValueError) as error:
            message = f"{type(error).__name__}: {error}"[:2000]
            try:
                return await self.job_service.fail(
                    db,
                    job_id=job_id,
                    lease_token=lease_token,
                    message=message,
                    now=self.clock(),
                )
            except ReviewJobLeaseLost:
                return None

        try:
            return await self.job_service.complete_with_report(
                db,
                job_id=job_id,
                lease_token=lease_token,
                report=report,
                now=self.clock(),
            )
        except ReviewJobLeaseLost:
            return None
