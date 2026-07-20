from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.plugin_submission import (
    PluginReviewCase,
    PluginSubmissionSnapshot,
    ReviewDecision,
)
from app.models.review_evidence import (
    ReviewEvidenceFinding,
    ReviewEvidenceRun,
    ReviewEvidenceWaiver,
)
from app.models.review_job import ReviewJob, ReviewJobStatus


@dataclass(frozen=True)
class ReviewMaintenanceStats:
    job_count: int
    evidence_run_count: int
    finding_count: int
    waiver_count: int
    cleanup_eligible_job_count: int
    cleanup_eligible_evidence_run_count: int


@dataclass(frozen=True)
class ReviewCleanupResult:
    dry_run: bool
    deleted_job_count: int
    deleted_evidence_run_count: int


class ReviewMaintenanceService:
    def __init__(
        self,
        *,
        keep_runs_per_snapshot: int | None = None,
        job_retention_days: int | None = None,
        evidence_retention_days: int | None = None,
    ) -> None:
        self.keep_runs_per_snapshot = (
            keep_runs_per_snapshot
            if keep_runs_per_snapshot is not None
            else settings.REVIEW_KEEP_RUNS_PER_SNAPSHOT
        )
        self.job_retention_days = (
            job_retention_days
            if job_retention_days is not None
            else settings.REVIEW_JOB_RETENTION_DAYS
        )
        self.evidence_retention_days = (
            evidence_retention_days
            if evidence_retention_days is not None
            else settings.REVIEW_EVIDENCE_RETENTION_DAYS
        )
        if self.keep_runs_per_snapshot < 1:
            raise ValueError("keep_runs_per_snapshot must be at least 1")

    async def stats(
        self,
        database: AsyncSession,
        *,
        now: datetime | None = None,
    ) -> ReviewMaintenanceStats:
        eligible_job_count, eligible_run_count = await self._eligible_counts(
            database, now=now or datetime.now(UTC)
        )
        counts = []
        for model in (
            ReviewJob,
            ReviewEvidenceRun,
            ReviewEvidenceFinding,
            ReviewEvidenceWaiver,
        ):
            counts.append(
                int(
                    (await database.scalar(select(func.count()).select_from(model)))
                    or 0
                )
            )
        return ReviewMaintenanceStats(
            job_count=counts[0],
            evidence_run_count=counts[1],
            finding_count=counts[2],
            waiver_count=counts[3],
            cleanup_eligible_job_count=eligible_job_count,
            cleanup_eligible_evidence_run_count=eligible_run_count,
        )

    async def _eligible_counts(
        self,
        database: AsyncSession,
        *,
        now: datetime,
    ) -> tuple[int, int]:
        naive_now = now.astimezone(UTC).replace(tzinfo=None) if now.tzinfo else now
        job_cutoff = naive_now - timedelta(days=self.job_retention_days)
        evidence_cutoff = naive_now - timedelta(days=self.evidence_retention_days)
        eligible_job_count = int(
            (
                await database.scalar(
                    select(func.count())
                    .select_from(ReviewJob)
                    .where(
                        ReviewJob.status.in_(
                            [ReviewJobStatus.COMPLETED, ReviewJobStatus.FAILED]
                        ),
                        ReviewJob.completed_at.is_not(None),
                        ReviewJob.completed_at < job_cutoff,
                    )
                )
            )
            or 0
        )
        ranked = self._ranked_evidence()
        eligible_run_count = int(
            (
                await database.scalar(
                    select(func.count())
                    .select_from(ranked)
                    .where(*self._eligible_evidence_predicates(ranked, evidence_cutoff))
                )
            )
            or 0
        )
        return eligible_job_count, eligible_run_count

    async def cleanup(
        self,
        database: AsyncSession,
        *,
        now: datetime | None = None,
        dry_run: bool = True,
    ) -> ReviewCleanupResult:
        eligible_jobs, eligible_runs = await self._eligible_ids(
            database, now=now or datetime.now(UTC)
        )
        if not dry_run:
            # The operational CLI owns its session. Restart the transaction so
            # candidates can be locked and protection predicates re-evaluated
            # immediately before deletion.
            await database.commit()
            async with database.begin():
                locked_jobs = set(
                    (
                        await database.scalars(
                            select(ReviewJob.id)
                            .where(ReviewJob.id.in_(eligible_jobs))
                            .with_for_update()
                        )
                    ).all()
                )
                locked_runs = set(
                    (
                        await database.scalars(
                            select(ReviewEvidenceRun.id)
                            .where(ReviewEvidenceRun.id.in_(eligible_runs))
                            .with_for_update()
                        )
                    ).all()
                )
                if locked_runs:
                    candidate_snapshot_ids = select(
                        ReviewEvidenceRun.snapshot_id
                    ).where(ReviewEvidenceRun.id.in_(locked_runs))
                    await database.scalars(
                        select(PluginSubmissionSnapshot.id)
                        .where(PluginSubmissionSnapshot.id.in_(candidate_snapshot_ids))
                        .with_for_update()
                    )
                rechecked_jobs, rechecked_runs = await self._eligible_ids(
                    database, now=now or datetime.now(UTC)
                )
                eligible_jobs = list(locked_jobs.intersection(rechecked_jobs))
                eligible_runs = list(locked_runs.intersection(rechecked_runs))
                if eligible_jobs:
                    await database.execute(
                        delete(ReviewJob).where(ReviewJob.id.in_(eligible_jobs))
                    )
                if eligible_runs:
                    await database.execute(
                        update(ReviewJob)
                        .where(ReviewJob.evidence_run_id.in_(eligible_runs))
                        .values(evidence_run_id=None)
                    )
                    await database.execute(
                        delete(ReviewEvidenceFinding).where(
                            ReviewEvidenceFinding.run_id.in_(eligible_runs)
                        )
                    )
                    await database.execute(
                        delete(ReviewEvidenceRun).where(
                            ReviewEvidenceRun.id.in_(eligible_runs)
                        )
                    )
        return ReviewCleanupResult(
            dry_run=dry_run,
            deleted_job_count=len(eligible_jobs),
            deleted_evidence_run_count=len(eligible_runs),
        )

    async def _eligible_ids(
        self,
        database: AsyncSession,
        *,
        now: datetime,
    ) -> tuple[list[int], list[int]]:
        naive_now = now.astimezone(UTC).replace(tzinfo=None) if now.tzinfo else now
        job_cutoff = naive_now - timedelta(days=self.job_retention_days)
        evidence_cutoff = naive_now - timedelta(days=self.evidence_retention_days)

        job_ids = list(
            (
                await database.scalars(
                    select(ReviewJob.id).where(
                        ReviewJob.status.in_(
                            [ReviewJobStatus.COMPLETED, ReviewJobStatus.FAILED]
                        ),
                        ReviewJob.completed_at.is_not(None),
                        ReviewJob.completed_at < job_cutoff,
                    )
                )
            ).all()
        )

        ranked = self._ranked_evidence()
        eligible_runs = list(
            (
                await database.scalars(
                    select(ranked.c.id).where(
                        *self._eligible_evidence_predicates(ranked, evidence_cutoff)
                    )
                )
            ).all()
        )
        return job_ids, eligible_runs

    @staticmethod
    def _ranked_evidence():
        return select(
            ReviewEvidenceRun.id.label("id"),
            ReviewEvidenceRun.snapshot_id.label("snapshot_id"),
            ReviewEvidenceRun.completed_at.label("completed_at"),
            func.row_number()
            .over(
                partition_by=ReviewEvidenceRun.snapshot_id,
                order_by=(
                    ReviewEvidenceRun.completed_at.desc(),
                    ReviewEvidenceRun.id.desc(),
                ),
            )
            .label("position"),
        ).subquery()

    def _eligible_evidence_predicates(self, ranked, evidence_cutoff: datetime):
        return (
            ranked.c.position > self.keep_runs_per_snapshot,
            ranked.c.completed_at < evidence_cutoff,
            ~exists(
                select(ReviewEvidenceWaiver.id).where(
                    ReviewEvidenceWaiver.evidence_run_id == ranked.c.id
                )
            ),
            ~exists(
                select(PluginReviewCase.id).where(
                    PluginReviewCase.snapshot_id == ranked.c.snapshot_id,
                    PluginReviewCase.decision == ReviewDecision.APPROVED,
                )
            ),
        )


review_maintenance_service = ReviewMaintenanceService()
