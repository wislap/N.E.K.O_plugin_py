import asyncio
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import (
    MAX_REVIEW_JOB_ATTEMPTS,
    MAX_REVIEW_JOB_RETRY_DELAY_SECONDS,
    settings,
)
from app.models.plugin_submission import PluginSubmissionSnapshot
from app.models.review_check import PLUGIN_VERIFY_CHECK_ID
from app.models.review_evidence import ReviewEvidenceStatus
from app.models.review_job import ReviewJob
from app.services.review_job_service import (
    ReviewJobLeaseLost,
    ReviewJobService,
    review_job_service,
)
from app.services.review_runner import (
    CompletedReportRunner,
    ReviewTarget,
    RunnerError,
    TransientRunnerError,
)

MIN_REVIEW_JOB_LEASE = timedelta(minutes=15)


class ReviewJobWorker:
    """Claim and resolve provider-backed review jobs outside the web process."""

    def __init__(
        self,
        *,
        runner: CompletedReportRunner | None = None,
        runners: Mapping[str, CompletedReportRunner] | None = None,
        job_service: ReviewJobService = review_job_service,
        clock: Callable[[], datetime] | None = None,
        lease_duration: timedelta = MIN_REVIEW_JOB_LEASE,
        max_attempts: int = settings.REVIEW_JOB_MAX_ATTEMPTS,
        retry_delay: timedelta = timedelta(
            seconds=settings.REVIEW_JOB_RETRY_DELAY_SECONDS
        ),
        workflow_discovery_max_attempts: int = (
            settings.REVIEW_WORKFLOW_DISCOVERY_MAX_ATTEMPTS
        ),
        workflow_discovery_retry_delay: timedelta = timedelta(
            seconds=settings.REVIEW_WORKFLOW_DISCOVERY_RETRY_DELAY_SECONDS
        ),
    ):
        if lease_duration < MIN_REVIEW_JOB_LEASE:
            raise ValueError("review worker lease duration must be at least 15 minutes")
        if (runner is None) == (runners is None):
            raise ValueError("configure either the default runner or an explicit runner map")
        if max_attempts < 1:
            raise ValueError("review worker max attempts must be positive")
        if max_attempts > MAX_REVIEW_JOB_ATTEMPTS:
            raise ValueError("review worker max attempts exceeds the safety limit")
        if retry_delay < timedelta(0):
            raise ValueError("review worker retry delay cannot be negative")
        if retry_delay > timedelta(seconds=MAX_REVIEW_JOB_RETRY_DELAY_SECONDS):
            raise ValueError("review worker retry delay exceeds the safety limit")
        if workflow_discovery_max_attempts < 1:
            raise ValueError("workflow discovery max attempts must be positive")
        if workflow_discovery_max_attempts > MAX_REVIEW_JOB_ATTEMPTS:
            raise ValueError("workflow discovery max attempts exceeds the safety limit")
        if workflow_discovery_retry_delay < timedelta(0):
            raise ValueError("workflow discovery retry delay cannot be negative")
        if workflow_discovery_retry_delay > timedelta(
            seconds=MAX_REVIEW_JOB_RETRY_DELAY_SECONDS
        ):
            raise ValueError("workflow discovery retry delay exceeds the safety limit")
        if runners is not None:
            self.runners = dict(runners)
        else:
            assert runner is not None
            self.runners = {PLUGIN_VERIFY_CHECK_ID: runner}
        self.job_service = job_service
        self.clock = clock or (lambda: datetime.now(UTC))
        self.lease_duration = lease_duration
        self.max_attempts = max_attempts
        self.retry_delay = retry_delay
        self.workflow_discovery_max_attempts = min(
            workflow_discovery_max_attempts,
            max_attempts,
        )
        self.workflow_discovery_retry_delay = workflow_discovery_retry_delay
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
            max_attempts=self.max_attempts,
            supported_check_ids=self.runners.keys(),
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
                plugin_id=snapshot.plugin_slug,
            )
            report = await asyncio.to_thread(
                runner.run,
                target,
                external_run_id=external_run_id,
            )
        except TransientRunnerError as error:
            message = f"{type(error).__name__}: {error}"[:2000]
            now = self.clock()
            is_workflow_discovery = error.diagnostic_code == "workflow_not_run"
            max_attempts = (
                self.workflow_discovery_max_attempts
                if is_workflow_discovery
                else self.max_attempts
            )
            retry_delay = (
                self.workflow_discovery_retry_delay
                if is_workflow_discovery
                else self.retry_delay
            )
            if error.retry_at is not None:
                retry_delay = max(retry_delay, error.retry_at - now)
                retry_delay = min(
                    retry_delay,
                    timedelta(seconds=MAX_REVIEW_JOB_RETRY_DELAY_SECONDS),
                )
            try:
                if attempt_count < max_attempts:
                    return await self.job_service.schedule_retry(
                        db,
                        job_id=job_id,
                        lease_token=lease_token,
                        message=message,
                        now=now,
                        retry_delay=retry_delay,
                        max_attempts=max_attempts,
                        diagnostic_code=error.diagnostic_code,
                        details_url=error.details_url,
                    )
                return await self._fail(
                    db,
                    job_id=job_id,
                    lease_token=lease_token,
                    message=message,
                    now=now,
                    diagnostic_code=error.diagnostic_code,
                    details_url=error.details_url,
                )
            except ReviewJobLeaseLost:
                return None
        except (OSError, RunnerError, ValueError) as error:
            return await self._fail(
                db,
                job_id=job_id,
                lease_token=lease_token,
                message=f"{type(error).__name__}: {error}"[:2000],
                diagnostic_code=getattr(error, "diagnostic_code", None),
                details_url=getattr(error, "details_url", None),
            )

        if (
            report.status == ReviewEvidenceStatus.ERROR
            and report.retryable
            and attempt_count < self.max_attempts
        ):
            try:
                return await self.job_service.schedule_retry(
                    db,
                    job_id=job_id,
                    lease_token=lease_token,
                    message="plugin verification provider failed temporarily",
                    now=self.clock(),
                    retry_delay=self.retry_delay,
                    max_attempts=self.max_attempts,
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
        except Exception as error:
            return await self._fail(
                db,
                job_id=job_id,
                lease_token=lease_token,
                message=(
                    f"{type(error).__name__}: failed to persist review result"
                ),
                diagnostic_code=(
                    getattr(error, "diagnostic_code", None)
                    or "review_persistence_failed"
                ),
                details_url=report.details_url,
            )

    async def _fail(
        self,
        db: AsyncSession,
        *,
        job_id: int,
        lease_token: str,
        message: str,
        now: datetime | None = None,
        diagnostic_code: str | None = None,
        details_url: str | None = None,
    ) -> ReviewJob | None:
        try:
            return await self.job_service.fail(
                db,
                job_id=job_id,
                lease_token=lease_token,
                message=message,
                now=now or self.clock(),
                diagnostic_code=diagnostic_code,
                details_url=details_url,
            )
        except ReviewJobLeaseLost:
            return None
