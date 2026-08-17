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

#: The sections the author-side submission detail can open. Notification deep
#: links may only carry one of these values; anything else is a programming
#: error in this module rather than user input.
AUTHOR_SUBMISSION_SECTIONS = frozenset(
    {
        "overview",
        "checks",
        "feedback",
        "messages",
        "revisions",
        "activity",
    }
)

#: Section used whenever an event is not tied to checks or to a single finding.
#: A concrete default keeps every author-side deep link section-qualified even
#: if a future call site forgets to pass one.
DEFAULT_AUTHOR_SUBMISSION_SECTION = "overview"


def author_submission_target_url(
    submission_id: int,
    *,
    section: str = DEFAULT_AUTHOR_SUBMISSION_SECTION,
    finding_id: int | None = None,
) -> str:
    """Extend the existing ``?submission=`` link with section / finding params.

    The author-side submission detail stays a query-param driven surface on
    ``/my/plugins``; no separate route is introduced for it.
    """
    if section not in AUTHOR_SUBMISSION_SECTIONS:
        raise ValueError(f"unknown submission detail section: {section!r}")
    target_url = f"/my/plugins?submission={submission_id}&section={section}"
    if finding_id is not None:
        target_url = f"{target_url}&finding={finding_id}"
    return target_url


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
            # Taking over the review changes the submission state and who acts
            # next, both of which are the overview status card's job. There is
            # no finding or check result to land on yet.
            section="overview",
        )

    async def comment_added(
        self,
        db: AsyncSession,
        *,
        submission_id: int,
        actor_id: int,
        comment_id: int,
    ) -> None:
        """Notify the author about a new review finding, whatever its severity.

        Responsibility already moves to the author for any unresolved finding
        (``_review_progress`` counts every severity), so the notification must
        not filter on severity either.
        """
        await self._notify_comment_event(
            db,
            submission_id=submission_id,
            actor_id=actor_id,
            comment_id=comment_id,
            event="added",
            title_key="notifications.review_comment_added.title",
            content_key="notifications.review_comment_added.content",
        )

    async def comment_reopened(
        self,
        db: AsyncSession,
        *,
        submission_id: int,
        actor_id: int,
        comment_id: int,
        event_id: int | None = None,
    ) -> None:
        """Notify the author that a resolved finding is open again."""
        await self._notify_comment_event(
            db,
            submission_id=submission_id,
            actor_id=actor_id,
            comment_id=comment_id,
            event="reopened",
            occurrence_id=event_id,
            title_key="notifications.review_comment_reopened.title",
            content_key="notifications.review_comment_reopened.content",
        )

    async def comment_updated(
        self,
        db: AsyncSession,
        *,
        submission_id: int,
        actor_id: int,
        comment_id: int,
        event_id: int | None = None,
    ) -> None:
        """Notify the author that a finding's content changed.

        Rewriting an unclear finding is exactly the case where the author has to
        be told, so every edit carries its own occurrence id and severity plays
        no part in the delivery decision.
        """
        await self._notify_comment_event(
            db,
            submission_id=submission_id,
            actor_id=actor_id,
            comment_id=comment_id,
            event="updated",
            occurrence_id=event_id,
            title_key="notifications.review_comment_updated.title",
            content_key="notifications.review_comment_updated.content",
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
            dedupe_key = f"review:{submission.id}:case:{case_id}:{decision.value}"
        elif decision == ReviewDecision.REJECTED:
            title_key = "notifications.rejected.title"
            content_key = "notifications.rejected.content"
            dedupe_key = f"review:{submission.id}:case:{case_id}:{decision.value}"
        elif decision in {
            ReviewDecision.CANCELED,
            ReviewDecision.SUPERSEDED,
        }:
            # Closing a submission without a verdict reads the same way to the
            # author whether a reviewer cancelled it or a newer revision
            # superseded it, so both decisions share one branch and one pair of
            # keys, kept apart from approved / rejected.
            title_key = "notifications.review_closed.title"
            content_key = "notifications.review_closed.content"
            # Submission plus the closing decision decide the key: the author
            # perceives the closure at submission level, and the decision value
            # keeps canceled and superseded apart. The case is deliberately left
            # out so one closing decision on one submission can never stage a
            # second notification.
            dedupe_key = f"review:{submission.id}:closed:{decision.value}"
        else:
            return
        await self._notify_author(
            db,
            submission=submission,
            actor_id=actor_id,
            title_key=title_key,
            content_key=content_key,
            dedupe_key=dedupe_key,
            # A verdict or a closure is read in the overview section, where the
            # review conclusion block lives.
            section="overview",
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
            # Both author-side failure branches are about a check result, so the
            # link opens the check section directly.
            target_url = author_submission_target_url(
                submission.id,
                section="checks",
            )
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
            # A waiver changes how a check result counts, so the check section
            # is where the author can see what it applies to.
            section="checks",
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
            # Revoking a waiver puts the underlying check result back in force,
            # so it points at the check section as well.
            section="checks",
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

    async def _notify_comment_event(
        self,
        db: AsyncSession,
        *,
        submission_id: int,
        actor_id: int,
        comment_id: int,
        event: str,
        title_key: str,
        content_key: str,
        occurrence_id: int | None = None,
    ) -> None:
        submission = await db.get(PluginSubmission, submission_id)
        if submission is None:
            return
        # Submission + finding + event type together decide the dedupe key, so a
        # repeated trigger of the same event on the same finding stays one row
        # while different findings or different events never collapse.
        dedupe_key = f"review:{submission.id}:comment:{comment_id}:{event}"
        if occurrence_id is not None:
            dedupe_key = f"{dedupe_key}:{occurrence_id}"
        await self._notify_author(
            db,
            submission=submission,
            actor_id=actor_id,
            title_key=title_key,
            content_key=content_key,
            dedupe_key=dedupe_key,
            # Every finding event lands on the finding itself: the review
            # feedback section, with this finding preselected.
            section="feedback",
            finding_id=comment_id,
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
        section: str = DEFAULT_AUTHOR_SUBMISSION_SECTION,
        finding_id: int | None = None,
    ) -> None:
        if submission.author_id == actor_id:
            return
        await NotificationService.add_once(
            db,
            user_id=submission.author_id,
            type="review_handoff",
            title_key=title_key,
            content_key=content_key,
            target_url=author_submission_target_url(
                submission.id,
                section=section,
                finding_id=finding_id,
            ),
            dedupe_key=dedupe_key,
        )


review_notification_service = ReviewNotificationService()
