from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import (
    PluginReviewCase,
    PluginSubmission,
    PluginSubmissionSnapshot,
    ReviewDecision,
)
from app.models.review_evidence import ReviewEvidenceStatus
from app.services.notification_service import NotificationService
from app.services.review_check_matrix import EVIDENCE_CONTRACT_DIAGNOSTICS


class ReviewNotificationService:
    """Stage durable notifications at concrete review responsibility handoffs."""

    async def review_started(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        reviewer_id: int,
        case_id: int,
    ) -> None:
        await self._notify_author(
            db,
            submission=submission,
            actor_id=reviewer_id,
            title_key="notifications.review_started.title",
            content_key="notifications.review_started.content",
            dedupe_key=f"review:{submission.id}:case:{case_id}:started",
        )

    async def blocking_comment(
        self,
        db: AsyncSession,
        *,
        submission_id: int,
        actor_id: int,
        comment_id: int,
        reopened_event_id: int | None = None,
    ) -> None:
        submission = await db.get(PluginSubmission, submission_id)
        if submission is None:
            return
        suffix = (
            f"comment:{comment_id}:reopened:{reopened_event_id}"
            if reopened_event_id is not None
            else f"comment:{comment_id}:blocking"
        )
        await self._notify_author(
            db,
            submission=submission,
            actor_id=actor_id,
            title_key="notifications.blocking_comment.title",
            content_key="notifications.blocking_comment.content",
            dedupe_key=f"review:{submission.id}:{suffix}",
        )

    async def concluded(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        case_id: int,
        decision: ReviewDecision,
    ) -> None:
        if decision == ReviewDecision.APPROVED:
            title_key = "notifications.approved.title"
            content_key = "notifications.approved.content"
        elif decision == ReviewDecision.REJECTED:
            title_key = "notifications.rejected.title"
            content_key = "notifications.rejected.content"
        else:
            return
        await self._notify_author(
            db,
            submission=submission,
            actor_id=actor_id,
            title_key=title_key,
            content_key=content_key,
            dedupe_key=f"review:{submission.id}:case:{case_id}:{decision.value}",
        )

    async def automated_check_finished(
        self,
        db: AsyncSession,
        *,
        submission_id: int,
        evidence_run_id: int,
        check_id: str,
        status: ReviewEvidenceStatus,
        diagnostic_code: str | None = None,
    ) -> None:
        submission = await db.get(PluginSubmission, submission_id)
        if submission is None:
            return
        evidence_contract_failure = (
            status == ReviewEvidenceStatus.FAILED
            and diagnostic_code in EVIDENCE_CONTRACT_DIAGNOSTICS
        )
        if status == ReviewEvidenceStatus.FAILED:
            if evidence_contract_failure:
                # Keep the author informed without assigning an author task;
                # responsibility remains in the reviewer queue.
                recipient_id = submission.author_id
                title_key = "notifications.evidence_incomplete.title"
                content_key = "notifications.evidence_incomplete.content"
            else:
                recipient_id = submission.author_id
                title_key = "notifications.check_failed.title"
                content_key = "notifications.check_failed.content"
            target_url = f"/my/plugins?submission={submission.id}"
        elif status in {
            ReviewEvidenceStatus.ERROR,
            ReviewEvidenceStatus.PASSED,
        }:
            recipient_id = None
            if submission.current_review_case_id is not None:
                recipient_id = await db.scalar(
                    select(PluginReviewCase.opened_by).where(
                        PluginReviewCase.id == submission.current_review_case_id
                    )
                )
            if recipient_id is None:
                return
            if status == ReviewEvidenceStatus.ERROR:
                title_key = "notifications.check_error.title"
                content_key = "notifications.check_error.content"
            else:
                title_key = "notifications.check_passed.title"
                content_key = "notifications.check_passed.content"
            target_url = f"/admin/review/workspace?submission={submission.id}"
        else:
            return
        await NotificationService.add_once(
            db,
            user_id=recipient_id,
            type="review_handoff",
            title_key=title_key,
            content_key=content_key,
            target_url=target_url,
            dedupe_key=(
                f"review:{submission.id}:check:{check_id}:"
                f"evidence:{evidence_run_id}:{status.value.lower()}"
            ),
        )
        if (
            evidence_contract_failure
            and submission.current_review_case_id is not None
        ):
            reviewer_id = await db.scalar(
                select(PluginReviewCase.opened_by).where(
                    PluginReviewCase.id == submission.current_review_case_id
                )
            )
            if reviewer_id is not None:
                await NotificationService.add_once(
                    db,
                    user_id=reviewer_id,
                    type="review_handoff",
                    title_key="notifications.evidence_incomplete_reviewer.title",
                    content_key=(
                        "notifications.evidence_incomplete_reviewer.content"
                    ),
                    target_url=(
                        f"/admin/review/workspace?submission={submission.id}"
                    ),
                    dedupe_key=(
                        f"review:{submission.id}:check:{check_id}:"
                        f"evidence:{evidence_run_id}:"
                        "evidence_contract_failed"
                    ),
                )

    async def waiver_applied(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        evidence_run_id: int,
    ) -> None:
        await self._notify_author(
            db,
            submission=submission,
            actor_id=actor_id,
            title_key="notifications.waiver_applied.title",
            content_key="notifications.waiver_applied.content",
            dedupe_key=f"review:{submission.id}:evidence:{evidence_run_id}:waived",
        )

    async def waiver_revoked(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        evidence_run_id: int,
    ) -> None:
        await self._notify_author(
            db,
            submission=submission,
            actor_id=actor_id,
            title_key="notifications.waiver_revoked.title",
            content_key="notifications.waiver_revoked.content",
            dedupe_key=f"review:{submission.id}:evidence:{evidence_run_id}:waiver-revoked",
        )

    async def automated_job_failed(
        self,
        db: AsyncSession,
        *,
        snapshot_id: int,
        job_id: int,
    ) -> None:
        snapshot = await db.get(PluginSubmissionSnapshot, snapshot_id)
        if snapshot is None:
            return
        submission = await db.get(PluginSubmission, snapshot.submission_id)
        if submission is None or submission.current_review_case_id is None:
            return
        reviewer_id = await db.scalar(
            select(PluginReviewCase.opened_by).where(
                PluginReviewCase.id == submission.current_review_case_id
            )
        )
        if reviewer_id is None:
            return
        await NotificationService.add_once(
            db,
            user_id=reviewer_id,
            type="review_handoff",
            title_key="notifications.job_failed.title",
            content_key="notifications.job_failed.content",
            target_url=f"/admin/review/workspace?submission={submission.id}",
            dedupe_key=f"review:{submission.id}:job:{job_id}:failed",
        )

    @staticmethod
    async def _notify_author(
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        title_key: str,
        content_key: str,
        dedupe_key: str,
    ) -> None:
        if submission.author_id == actor_id:
            return
        await NotificationService.add_once(
            db,
            user_id=submission.author_id,
            type="review_handoff",
            title_key=title_key,
            content_key=content_key,
            target_url=f"/my/plugins?submission={submission.id}",
            dedupe_key=dedupe_key,
        )


review_notification_service = ReviewNotificationService()
