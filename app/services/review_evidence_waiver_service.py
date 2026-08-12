from __future__ import annotations
from app.i18n import tr

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utc_now
from app.models.plugin_submission import PluginSubmission
from app.models.review_evidence import ReviewEvidenceRun, ReviewEvidenceWaiver
from app.schemas.review_approval import AutomatedCheckState
from app.services.review_approval_policy import review_approval_policy
from app.services.review_notification_service import (
    ReviewNotificationService,
    review_notification_service,
)
from app.services.transactions import commit_or_rollback


class ReviewEvidenceWaiverService:
    """Create and revoke audited waivers for the current failed Ruff result."""

    def __init__(
        self,
        *,
        notification_service: ReviewNotificationService = review_notification_service,
    ):
        self.notification_service = notification_service

    async def create(
        self,
        db: AsyncSession,
        *,
        evidence_run_id: int,
        actor_id: int,
        reason: str,
    ) -> ReviewEvidenceWaiver:
        normalized_reason = reason.strip()
        if len(normalized_reason) < 10:
            raise ValueError(tr('api.auto.review_evidence_waiver_service.ruffExemptionReasonRequiresAtLeast10Characters'))

        evidence = await db.get(ReviewEvidenceRun, evidence_run_id)
        if evidence is None:
            raise ValueError(tr('api.auto.review_evidence_waiver_service.theAutomaticReviewResultDoesNotExist'))
        submission = await db.scalar(
            select(PluginSubmission).where(
                PluginSubmission.current_snapshot_id == evidence.snapshot_id
            )
        )
        if submission is None:
            raise ValueError(tr('api.auto.review_evidence_waiver_service.onlyTheAutomaticReviewResultsOfTheCurrent'))
        automated_check = await review_approval_policy.automated_check(
            db,
            snapshot_id=evidence.snapshot_id,
        )
        if (
            automated_check.state != AutomatedCheckState.FAILED
            or automated_check.evidence_run_id != evidence.id
        ):
            raise ValueError(tr('api.auto.review_evidence_waiver_service.onlyCurrentFailedRuffChecksCanBeExempted'))
        if automated_check.waiver is not None:
            raise ValueError(tr('api.auto.review_evidence_waiver_service.thereIsAlreadyAValidExemptionForThe2'))
        if not automated_check.waiver_eligible:
            raise ValueError(tr('api.auto.review_evidence_waiver_service.onlyRuffCheckResultsAreExemptOtherTool'))

        waiver = ReviewEvidenceWaiver(
            evidence_run_id=evidence.id,
            actor_id=actor_id,
            reason=normalized_reason,
        )
        try:
            async with commit_or_rollback(db):
                db.add(waiver)
                await db.flush()
                await self.notification_service.waiver_applied(
                    db,
                    submission=submission,
                    actor_id=actor_id,
                    evidence_run_id=evidence.id,
                )
        except IntegrityError:
            raise ValueError(tr('api.auto.review_evidence_waiver_service.thereIsAlreadyAValidExemptionForThe2')) from None
        await db.refresh(waiver)
        return waiver

    async def revoke(
        self,
        db: AsyncSession,
        *,
        evidence_run_id: int,
        actor_id: int,
    ) -> ReviewEvidenceWaiver:
        active_waiver = await db.scalar(
            select(ReviewEvidenceWaiver).where(
                ReviewEvidenceWaiver.evidence_run_id == evidence_run_id,
                ReviewEvidenceWaiver.revoked_at.is_(None),
            )
        )
        if active_waiver is None:
            raise ValueError(tr('api.auto.review_evidence_waiver_service.thereAreNoValidExemptionsForTheCurrent2'))
        evidence = await db.get(ReviewEvidenceRun, evidence_run_id)
        submission = (
            await db.scalar(
                select(PluginSubmission).where(
                    PluginSubmission.current_snapshot_id == evidence.snapshot_id
                )
            )
            if evidence is not None
            else None
        )
        waiver_id = active_waiver.id
        revoked_at = utc_now()
        async with commit_or_rollback(db):
            result = await db.execute(
                update(ReviewEvidenceWaiver)
                .where(
                    ReviewEvidenceWaiver.id == waiver_id,
                    ReviewEvidenceWaiver.revoked_at.is_(None),
                )
                .values(revoked_at=revoked_at, revoked_by=actor_id)
            )
            if result.rowcount != 1:
                raise ValueError(tr('api.auto.review_evidence_waiver_service.thereAreNoValidExemptionsForTheCurrent2'))
            if submission is not None:
                await self.notification_service.waiver_revoked(
                    db,
                    submission=submission,
                    actor_id=actor_id,
                    evidence_run_id=evidence_run_id,
                )
        waiver = await db.get(ReviewEvidenceWaiver, waiver_id)
        if waiver is None:
            raise RuntimeError("Ruff waiver disappeared after revocation")
        return waiver


review_evidence_waiver_service = ReviewEvidenceWaiverService()
