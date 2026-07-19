from __future__ import annotations

import asyncio
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.review_evidence import ReviewEvidenceRun
from app.services.deterministic_review_runner import ReviewTarget
from app.services.review_evidence_service import (
    ReviewEvidenceReport,
    ReviewEvidenceService,
    review_evidence_service,
)


class CompletedReportRunner(Protocol):
    def run(
        self,
        target: ReviewTarget,
        *,
        external_run_id: str,
    ) -> ReviewEvidenceReport: ...


class DeterministicReviewJob:
    """Orchestrate one trusted runner invocation outside the Market web process."""

    def __init__(
        self,
        *,
        runner: CompletedReportRunner,
        evidence_service: ReviewEvidenceService = review_evidence_service,
    ):
        self.runner = runner
        self.evidence_service = evidence_service

    async def run(
        self,
        db: AsyncSession,
        *,
        submission_id: int,
        snapshot_id: int,
        external_run_id: str,
    ) -> ReviewEvidenceRun:
        snapshot = await self.evidence_service.get_submission_snapshot(
            db,
            submission_id=submission_id,
            snapshot_id=snapshot_id,
        )
        if snapshot is None:
            raise ValueError("submission snapshot does not exist")
        if not snapshot.resolved_commit:
            raise ValueError("submission snapshot has no immutable commit")

        target = ReviewTarget(
            submission_id=submission_id,
            snapshot_id=snapshot_id,
            repo_url=snapshot.repo_url,
            commit_sha=snapshot.resolved_commit,
        )
        report = await asyncio.to_thread(
            self.runner.run,
            target,
            external_run_id=external_run_id,
        )
        return await self.evidence_service.record_completed_report(
            db,
            snapshot=snapshot,
            report=report,
        )
