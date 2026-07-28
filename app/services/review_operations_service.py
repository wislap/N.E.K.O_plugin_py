from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.review_evidence import ReviewEvidenceRun, ReviewEvidenceStatus
from app.models.review_job import ReviewJob, ReviewJobStatus
from app.models.review_worker import ReviewWorkerInstance
from app.services.review_maintenance_service import (
    ReviewMaintenanceService,
    review_maintenance_service,
)
from app.services.review_worker_presence_service import WORKER_PRESENCE_RETENTION


@dataclass(frozen=True)
class ReviewQueueOperations:
    queued: int
    running: int
    retry_scheduled: int
    next_retry_at: datetime | None
    completed_last_24h: int
    failed_last_24h: int
    terminal_last_24h: int
    failure_rate_last_24h: float
    oldest_queued_at: datetime | None


@dataclass(frozen=True)
class ReviewActiveJobOperations:
    job_id: int
    snapshot_id: int
    check_id: str
    worker_id: str | None
    started_at: datetime | None
    lease_expires_at: datetime | None


@dataclass(frozen=True)
class ReviewWorkerOperations:
    worker_id: str
    health: str
    activity: str
    current_job_id: int | None
    started_at: datetime
    last_seen_at: datetime
    stopped_at: datetime | None


@dataclass(frozen=True)
class ReviewOperations:
    generated_at: datetime
    queue: ReviewQueueOperations
    active_jobs: list[ReviewActiveJobOperations]
    workers: list[ReviewWorkerOperations]
    maintenance: dict[str, int]


class ReviewOperationsService:
    worker_stale_after = timedelta(seconds=45)

    def __init__(
        self,
        *,
        maintenance_service: ReviewMaintenanceService = review_maintenance_service,
    ) -> None:
        self.maintenance_service = maintenance_service

    async def snapshot(
        self,
        database: AsyncSession,
        *,
        now: datetime | None = None,
    ) -> ReviewOperations:
        generated_at = (now or datetime.now(UTC)).astimezone(UTC)
        naive_now = generated_at.replace(tzinfo=None)
        recent_cutoff = naive_now - timedelta(hours=24)
        recently_terminal = (
            ReviewJob.status.in_(
                (ReviewJobStatus.COMPLETED, ReviewJobStatus.FAILED)
            )
            & (ReviewJob.completed_at >= recent_cutoff)
        )
        infrastructure_failure = recently_terminal & (
            (ReviewJob.status == ReviewJobStatus.FAILED)
            | (
                (ReviewJob.status == ReviewJobStatus.COMPLETED)
                & (ReviewEvidenceRun.status == ReviewEvidenceStatus.ERROR)
            )
        )
        counts = (
            await database.execute(
                select(
                    func.sum(
                        case((ReviewJob.status == ReviewJobStatus.QUEUED, 1), else_=0)
                    ),
                    func.sum(
                        case((ReviewJob.status == ReviewJobStatus.RUNNING, 1), else_=0)
                    ),
                    func.sum(
                        case(
                            (
                                (ReviewJob.status == ReviewJobStatus.QUEUED)
                                & (ReviewJob.next_attempt_at.is_not(None)),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    func.min(
                        case(
                            (
                                (ReviewJob.status == ReviewJobStatus.QUEUED)
                                & (ReviewJob.next_attempt_at.is_not(None)),
                                ReviewJob.next_attempt_at,
                            ),
                            else_=None,
                        )
                    ),
                    func.sum(
                        case(
                            (
                                (ReviewJob.status == ReviewJobStatus.COMPLETED)
                                & (ReviewJob.completed_at >= recent_cutoff),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    func.sum(
                        case((infrastructure_failure, 1), else_=0)
                    ),
                    func.sum(
                        case((recently_terminal, 1), else_=0)
                    ),
                    func.min(
                        case(
                            (
                                ReviewJob.status == ReviewJobStatus.QUEUED,
                                ReviewJob.created_at,
                            ),
                            else_=None,
                        )
                    ),
                ).outerjoin(
                    ReviewEvidenceRun,
                    ReviewEvidenceRun.id == ReviewJob.evidence_run_id,
                )
            )
        ).one()
        (
            queued,
            running,
            retry_scheduled,
            next_retry_at,
            completed,
            failed,
            recent_total,
            oldest_queued_at,
        ) = (
            int(counts[0] or 0),
            int(counts[1] or 0),
            int(counts[2] or 0),
            counts[3],
            int(counts[4] or 0),
            int(counts[5] or 0),
            int(counts[6] or 0),
            counts[7],
        )
        active_jobs = [
            ReviewActiveJobOperations(
                job_id=job.id,
                snapshot_id=job.snapshot_id,
                check_id=job.check_id,
                worker_id=job.lease_owner,
                started_at=job.started_at,
                lease_expires_at=job.lease_expires_at,
            )
            for job in await database.scalars(
                select(ReviewJob)
                .where(ReviewJob.status == ReviewJobStatus.RUNNING)
                .order_by(ReviewJob.started_at.asc(), ReviewJob.id.asc())
            )
        ]
        maintenance = await self.maintenance_service.stats(database, now=generated_at)
        workers = [
            self._worker(worker, naive_now=naive_now)
            for worker in await database.scalars(
                select(ReviewWorkerInstance)
                .where(
                    ReviewWorkerInstance.last_seen_at
                    >= naive_now - WORKER_PRESENCE_RETENTION
                )
                .order_by(
                    ReviewWorkerInstance.last_seen_at.desc(),
                    ReviewWorkerInstance.worker_id.asc(),
                )
            )
        ]
        return ReviewOperations(
            generated_at=generated_at,
            queue=ReviewQueueOperations(
                queued=queued,
                running=running,
                retry_scheduled=retry_scheduled,
                next_retry_at=next_retry_at,
                completed_last_24h=completed,
                failed_last_24h=failed,
                terminal_last_24h=recent_total,
                failure_rate_last_24h=(failed / recent_total if recent_total else 0.0),
                oldest_queued_at=oldest_queued_at,
            ),
            active_jobs=active_jobs,
            workers=workers,
            maintenance={
                **maintenance.__dict__,
                "keep_runs_per_snapshot": self.maintenance_service.keep_runs_per_snapshot,
                "job_retention_days": self.maintenance_service.job_retention_days,
                "evidence_retention_days": self.maintenance_service.evidence_retention_days,
            },
        )

    def _worker(
        self,
        worker: ReviewWorkerInstance,
        *,
        naive_now: datetime,
    ) -> ReviewWorkerOperations:
        if worker.stopped_at is not None:
            health = "offline"
        elif worker.last_seen_at < naive_now - self.worker_stale_after:
            health = "stale"
        else:
            health = "healthy"
        if health == "offline":
            activity = "offline"
        elif worker.current_job_id is not None:
            activity = "running"
        else:
            activity = "idle"
        return ReviewWorkerOperations(
            worker_id=worker.worker_id,
            health=health,
            activity=activity,
            current_job_id=worker.current_job_id,
            started_at=worker.started_at,
            last_seen_at=worker.last_seen_at,
            stopped_at=worker.stopped_at,
        )


review_operations_service = ReviewOperationsService()
