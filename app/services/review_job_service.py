from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import and_, func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import (
    MAX_REVIEW_JOB_ATTEMPTS,
    MAX_REVIEW_JOB_RETRY_DELAY_SECONDS,
    settings,
)
from app.models.plugin_submission import PluginSubmissionSnapshot
from app.models.review_check import PLUGIN_VERIFY_CHECK_ID
from app.models.review_job import ReviewJob, ReviewJobStatus
from app.services.review_check_catalog import review_check_catalog
from app.services.review_evidence_service import (
    FULL_GIT_COMMIT,
    ReviewEvidenceReport,
    ReviewEvidenceService,
    review_evidence_service,
)
from app.services.review_notification_service import (
    ReviewNotificationService,
    review_notification_service,
)
from app.services.transactions import commit_or_rollback

ACTIVE_JOB_STATUSES = (ReviewJobStatus.QUEUED, ReviewJobStatus.RUNNING)


class ReviewJobLeaseLost(ValueError):
    """The worker no longer owns a live lease for this review job."""


class ReviewJobService:
    def __init__(
        self,
        *,
        evidence_service: ReviewEvidenceService = review_evidence_service,
        notification_service: ReviewNotificationService = review_notification_service,
    ):
        self.evidence_service = evidence_service
        self.notification_service = notification_service

    async def enqueue(
        self,
        db: AsyncSession,
        *,
        snapshot: PluginSubmissionSnapshot,
        requested_by: int,
        check_id: str = PLUGIN_VERIFY_CHECK_ID,
    ) -> ReviewJob:
        try:
            async with commit_or_rollback(db):
                job = await self.stage_enqueue(
                    db,
                    snapshot=snapshot,
                    requested_by=requested_by,
                    check_id=check_id,
                )
            return job
        except IntegrityError:
            replayed = await self.active_for_snapshot(db, snapshot.id, check_id=check_id)
            if replayed is not None:
                return replayed
            raise

    async def stage_enqueue(
        self,
        db: AsyncSession,
        *,
        snapshot: PluginSubmissionSnapshot,
        requested_by: int,
        check_id: str = PLUGIN_VERIFY_CHECK_ID,
    ) -> ReviewJob:
        """Stage an idempotent job inside the caller's transaction."""
        if not FULL_GIT_COMMIT.fullmatch((snapshot.resolved_commit or "").lower()):
            raise ValueError("snapshot must have a full immutable commit before review can run")

        normalized_check_id = review_check_catalog.require(check_id).check_id
        existing = await self.active_for_snapshot(
            db,
            snapshot.id,
            check_id=normalized_check_id,
        )
        if existing is not None:
            return existing

        job = ReviewJob(
            snapshot_id=snapshot.id,
            requested_by=requested_by,
            check_id=normalized_check_id,
            status=ReviewJobStatus.QUEUED,
        )
        try:
            async with db.begin_nested():
                db.add(job)
                await db.flush()
            return job
        except IntegrityError:
            replayed = await self.active_for_snapshot(
                db,
                snapshot.id,
                check_id=normalized_check_id,
            )
            if replayed is not None:
                return replayed
            raise

    async def active_for_snapshot(
        self,
        db: AsyncSession,
        snapshot_id: int,
        *,
        check_id: str = PLUGIN_VERIFY_CHECK_ID,
    ) -> ReviewJob | None:
        result = await db.execute(
            select(ReviewJob)
            .where(
                ReviewJob.snapshot_id == snapshot_id,
                ReviewJob.check_id == check_id,
                ReviewJob.status.in_(ACTIVE_JOB_STATUSES),
            )
            .order_by(ReviewJob.id.desc())
        )
        return result.scalars().first()

    async def list_for_snapshot(
        self,
        db: AsyncSession,
        snapshot_id: int,
    ) -> list[ReviewJob]:
        result = await db.execute(
            select(ReviewJob)
            .where(ReviewJob.snapshot_id == snapshot_id)
            .order_by(ReviewJob.created_at.desc(), ReviewJob.id.desc())
        )
        return list(result.scalars().all())

    async def claim_next(
        self,
        db: AsyncSession,
        *,
        worker_id: str,
        now: datetime,
        lease_duration: timedelta,
        max_attempts: int = settings.REVIEW_JOB_MAX_ATTEMPTS,
        supported_check_ids: Collection[str] | None = None,
    ) -> ReviewJob | None:
        owner = worker_id.strip()
        if not owner or len(owner) > 120:
            raise ValueError("worker id is missing or too long")
        if now.tzinfo is None:
            raise ValueError("job lease time must include a timezone")
        if lease_duration <= timedelta(0):
            raise ValueError("job lease duration must be positive")
        if max_attempts < 1:
            raise ValueError("review job max attempts must be positive")
        if max_attempts > MAX_REVIEW_JOB_ATTEMPTS:
            raise ValueError("review job max attempts exceeds the safety limit")
        supported = (
            tuple(sorted({check_id.strip() for check_id in supported_check_ids if check_id.strip()}))
            if supported_check_ids is not None
            else None
        )
        if supported_check_ids is not None and not supported:
            return None
        check_scope = ReviewJob.check_id.in_(supported) if supported else true()

        claimed_at = now.astimezone(UTC).replace(tzinfo=None)
        expires_at = (now.astimezone(UTC) + lease_duration).replace(tzinfo=None)
        exhausted = and_(
            check_scope,
            or_(
                and_(
                    ReviewJob.status == ReviewJobStatus.QUEUED,
                    ReviewJob.attempt_count >= max_attempts,
                ),
                and_(
                    ReviewJob.status == ReviewJobStatus.RUNNING,
                    ReviewJob.lease_expires_at <= claimed_at,
                    ReviewJob.attempt_count >= max_attempts,
                ),
            ),
        )
        exhausted_jobs = list(
            (
                await db.execute(
                    select(ReviewJob.id, ReviewJob.snapshot_id).where(exhausted)
                )
            ).all()
        )
        await db.execute(
            update(ReviewJob)
            .where(exhausted)
            .values(
                status=ReviewJobStatus.FAILED,
                lease_token=None,
                lease_owner=None,
                lease_expires_at=None,
                next_attempt_at=None,
                failure_message=func.coalesce(
                    ReviewJob.failure_message,
                    "automatic review attempts exhausted",
                ),
                completed_at=claimed_at,
                updated_at=claimed_at,
            )
        )
        for exhausted_job_id, snapshot_id in exhausted_jobs:
            await self.notification_service.automated_job_failed(
                db,
                snapshot_id=snapshot_id,
                job_id=exhausted_job_id,
            )
        await db.commit()
        claimable = and_(
            check_scope,
            or_(
                and_(
                    ReviewJob.status == ReviewJobStatus.QUEUED,
                    ReviewJob.attempt_count < max_attempts,
                    or_(
                        ReviewJob.next_attempt_at.is_(None),
                        ReviewJob.next_attempt_at <= claimed_at,
                    ),
                ),
                and_(
                    ReviewJob.status == ReviewJobStatus.RUNNING,
                    ReviewJob.lease_expires_at <= claimed_at,
                    ReviewJob.attempt_count < max_attempts,
                ),
            ),
        )
        candidate_query = (
            select(ReviewJob.id)
            .where(claimable)
            .order_by(ReviewJob.created_at.asc(), ReviewJob.id.asc())
        )
        if db.get_bind().dialect.name == "postgresql":
            candidate_query = candidate_query.with_for_update(
                skip_locked=True
            ).limit(1)
        else:
            candidate_query = candidate_query.limit(10)
        candidates = list((await db.scalars(candidate_query)).all())
        for job_id in candidates:
            lease_token = uuid4().hex
            result = await db.execute(
                update(ReviewJob)
                .where(ReviewJob.id == job_id, claimable)
                .values(
                    status=ReviewJobStatus.RUNNING,
                    attempt_count=ReviewJob.attempt_count + 1,
                    lease_token=lease_token,
                    lease_owner=owner,
                    lease_expires_at=expires_at,
                    next_attempt_at=None,
                    failure_message=None,
                    started_at=func.coalesce(ReviewJob.started_at, claimed_at),
                    updated_at=claimed_at,
                )
            )
            if result.rowcount == 1:
                await db.commit()
                return await self._get(db, job_id)
            await db.rollback()
        return None

    async def schedule_retry(
        self,
        db: AsyncSession,
        *,
        job_id: int,
        lease_token: str,
        message: str,
        now: datetime,
        retry_delay: timedelta,
        max_attempts: int = settings.REVIEW_JOB_MAX_ATTEMPTS,
        diagnostic_code: str | None = None,
        details_url: str | None = None,
    ) -> ReviewJob:
        failure_message = message.strip()
        if not failure_message or len(failure_message) > 2000:
            raise ValueError("review job failure message is missing or too long")
        if retry_delay < timedelta(0):
            raise ValueError("review job retry delay cannot be negative")
        if retry_delay > timedelta(seconds=MAX_REVIEW_JOB_RETRY_DELAY_SECONDS):
            raise ValueError("review job retry delay exceeds the safety limit")
        if max_attempts < 1:
            raise ValueError("review job max attempts must be positive")
        if max_attempts > MAX_REVIEW_JOB_ATTEMPTS:
            raise ValueError("review job max attempts exceeds the safety limit")
        self._validate_diagnostics(diagnostic_code, details_url)
        scheduled_at = self._database_time(now)
        next_attempt_at = self._database_time(now + retry_delay)
        result = await db.execute(
            update(ReviewJob)
            .where(
                ReviewJob.id == job_id,
                ReviewJob.status == ReviewJobStatus.RUNNING,
                ReviewJob.lease_token == lease_token,
                ReviewJob.lease_expires_at > scheduled_at,
                ReviewJob.attempt_count < max_attempts,
            )
            .values(
                status=ReviewJobStatus.QUEUED,
                lease_token=None,
                lease_owner=None,
                lease_expires_at=None,
                next_attempt_at=next_attempt_at,
                failure_message=failure_message,
                diagnostic_code=diagnostic_code,
                details_url=details_url,
                completed_at=None,
                updated_at=scheduled_at,
            )
        )
        if result.rowcount != 1:
            await db.rollback()
            raise ReviewJobLeaseLost("review job lease is no longer owned by this worker")
        await db.commit()
        return await self._get(db, job_id)

    async def fail(
        self,
        db: AsyncSession,
        *,
        job_id: int,
        lease_token: str,
        message: str,
        now: datetime,
        diagnostic_code: str | None = None,
        details_url: str | None = None,
    ) -> ReviewJob:
        failure_message = message.strip()
        if not failure_message or len(failure_message) > 2000:
            raise ValueError("review job failure message is missing or too long")
        self._validate_diagnostics(diagnostic_code, details_url)
        job = await self._get(db, job_id)
        completed_at = self._database_time(now)
        result = await db.execute(
            update(ReviewJob)
            .where(
                ReviewJob.id == job_id,
                ReviewJob.status == ReviewJobStatus.RUNNING,
                ReviewJob.lease_token == lease_token,
                ReviewJob.lease_expires_at > completed_at,
            )
            .values(
                status=ReviewJobStatus.FAILED,
                lease_token=None,
                lease_owner=None,
                lease_expires_at=None,
                next_attempt_at=None,
                failure_message=failure_message,
                diagnostic_code=diagnostic_code,
                details_url=details_url,
                completed_at=completed_at,
                updated_at=completed_at,
            )
        )
        if result.rowcount != 1:
            await db.rollback()
            raise ReviewJobLeaseLost("review job lease is no longer owned by this worker")
        await self.notification_service.automated_job_failed(
            db,
            snapshot_id=job.snapshot_id,
            job_id=job.id,
        )
        await db.commit()
        return await self._get(db, job_id)

    async def complete_with_report(
        self,
        db: AsyncSession,
        *,
        job_id: int,
        lease_token: str,
        report: ReviewEvidenceReport,
        now: datetime,
    ) -> ReviewJob:
        job = await self._get(db, job_id)
        if report.check_id != job.check_id:
            raise ValueError("review evidence check does not match the claimed job")
        snapshot = await db.get(PluginSubmissionSnapshot, job.snapshot_id)
        if snapshot is None:
            raise ValueError("review job snapshot no longer exists")

        try:
            evidence = await self.evidence_service.stage_completed_report(
                db,
                snapshot=snapshot,
                report=report,
            )

            completed_at = self._database_time(now)
            result = await db.execute(
                update(ReviewJob)
                .where(
                    ReviewJob.id == job_id,
                    ReviewJob.status == ReviewJobStatus.RUNNING,
                    ReviewJob.lease_token == lease_token,
                    ReviewJob.lease_expires_at > completed_at,
                )
                .values(
                    status=ReviewJobStatus.COMPLETED,
                    evidence_run_id=evidence.id,
                    lease_token=None,
                    lease_owner=None,
                    lease_expires_at=None,
                    next_attempt_at=None,
                    failure_message=None,
                    diagnostic_code=None,
                    details_url=evidence.details_url,
                    completed_at=completed_at,
                    updated_at=completed_at,
                )
            )
            if result.rowcount != 1:
                raise ReviewJobLeaseLost(
                    "review job lease is no longer owned by this worker"
                )
            await self.notification_service.automated_check_finished(
                db,
                submission_id=snapshot.submission_id,
                evidence_run_id=evidence.id,
                check_id=job.check_id,
                status=report.status,
                diagnostic_code=report.diagnostic_code,
            )
            await db.commit()
        except Exception:
            await db.rollback()
            raise
        return await self._get(db, job_id)

    async def _get(self, db: AsyncSession, job_id: int) -> ReviewJob:
        result = await db.execute(
            select(ReviewJob)
            .where(ReviewJob.id == job_id)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one()

    @staticmethod
    def _database_time(value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("review job timestamp must include a timezone")
        return value.astimezone(UTC).replace(tzinfo=None)

    @staticmethod
    def _validate_diagnostics(
        diagnostic_code: str | None,
        details_url: str | None,
    ) -> None:
        if diagnostic_code is not None and (
            not diagnostic_code.strip() or len(diagnostic_code) > 80
        ):
            raise ValueError("review job diagnostic code is missing or too long")
        if details_url is not None and len(details_url) > 500:
            raise ValueError("review job details URL is too long")


review_job_service = ReviewJobService()
