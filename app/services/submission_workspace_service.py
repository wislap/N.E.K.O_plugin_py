from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_submission import PluginSubmission, ReviewDecision, SubmissionStatus
from app.schemas.plugin_submission import ReviewProgressActor
from app.schemas.review_check import ReviewCheckConclusion, ReviewCheckMatrix
from app.schemas.review_timeline import ReviewTimelineItem, ReviewTimelineKind
from app.schemas.submission_review_visibility import (
    AuthorReviewCheck,
    AuthorReviewCheckMatrix,
    AuthorReviewEvidenceCollection,
    AuthorReviewEvidenceRun,
)
from app.schemas.submission_workspace import (
    SubmissionWorkspace,
    SubmissionWorkspaceActivity,
    SubmissionWorkspaceActivityGroup,
    SubmissionWorkspaceActivityImportance,
    SubmissionWorkspaceAutomatedReview,
    SubmissionWorkspaceFeedbackItem,
    SubmissionWorkspaceFeedbackDisposition,
    SubmissionWorkspaceOverview,
    SubmissionWorkspaceRevision,
)
from app.services.conversation_surface_service import conversation_surface_service
from app.services.review_evidence_service import ReviewEvidenceService, review_evidence_service
from app.services.review_finding_diff_service import (
    ReviewFindingDiffService,
    review_finding_diff_service,
)
from app.services.review_check_matrix import is_author_action_diagnostic
from app.services.review_timeline_service import ReviewTimelineService, review_timeline_service


class SubmissionWorkspaceService:
    """Build the author-facing read model for one submission."""

    def __init__(
        self,
        *,
        evidence_service: ReviewEvidenceService = review_evidence_service,
        finding_diff_service: ReviewFindingDiffService = review_finding_diff_service,
        timeline_service: ReviewTimelineService = review_timeline_service,
    ):
        self.evidence_service = evidence_service
        self.finding_diff_service = finding_diff_service
        self.timeline_service = timeline_service

    async def build(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        evaluated_matrix: ReviewCheckMatrix | None,
        activity_cursor: str | None = None,
    ) -> SubmissionWorkspace:
        snapshot = submission.current_snapshot
        matrix = None
        evidence = None
        finding_diff = None
        if snapshot is not None:
            if evaluated_matrix is None:
                raise ValueError("current submission snapshot requires a check matrix")
            matrix = AuthorReviewCheckMatrix(
                snapshot_id=evaluated_matrix.snapshot_id,
                commit_sha=evaluated_matrix.commit_sha,
                checks=[
                    AuthorReviewCheck.model_validate(check)
                    for check in evaluated_matrix.checks
                ],
            )
            source_snapshot_id, reuse_reason, runs = (
                await self.evidence_service.list_for_target(db, snapshot)
            )
            evidence = AuthorReviewEvidenceCollection(
                snapshot_id=snapshot.id,
                source_snapshot_id=source_snapshot_id,
                reuse_reason=reuse_reason,
                commit_sha=snapshot.resolved_commit,
                runs=[AuthorReviewEvidenceRun.model_validate(run) for run in runs],
            )
            finding_diff = await self.finding_diff_service.compare(
                db,
                submission_id=submission.id,
                snapshot_id=snapshot.id,
            )

        timeline_page = await self.timeline_service.list_for_submission(
            db,
            submission=submission,
            include_internal_details=False,
            limit=201,
            cursor=activity_cursor,
        )
        has_older_activity = len(timeline_page) > 200
        timeline = timeline_page[-200:]
        total_activity_count = await self.timeline_service.count_for_submission(
            db,
            submission=submission,
            snapshot_ids=(item.id for item in submission.snapshots),
        )
        snapshot_by_id = {item.id: item for item in submission.snapshots}
        for item in timeline:
            item_snapshot = snapshot_by_id.get(item.snapshot_id)
            if item_snapshot is None:
                continue
            item.metadata = {
                **item.metadata,
                "revision_number": item_snapshot.revision_number,
                "commit_sha": item_snapshot.resolved_commit,
                "submitted_ref": item_snapshot.submitted_ref,
            }
        feedback = []
        revisions = []
        # One batch query for every finding on this submission: the feedback list
        # holds all cases' comments, so a per-finding lookup would be N+1.
        thread_by_comment = await conversation_surface_service.finding_thread_summaries(
            db,
            comment_ids=[
                comment.id
                for review_case in submission.review_cases
                for comment in review_case.comments
            ],
        )
        case_by_snapshot = {case.snapshot_id: case for case in submission.review_cases}
        revision_by_snapshot = {
            item.id: item.revision_number for item in submission.snapshots
        }
        latest_superseded_case_id = None
        if (
            submission.status != SubmissionStatus.CLOSED
            and submission.current_review_case_id is None
        ):
            superseded_cases = (
                review_case
                for review_case in submission.review_cases
                if review_case.decision == ReviewDecision.SUPERSEDED
            )
            latest_superseded_case = max(
                superseded_cases,
                key=lambda review_case: (
                    revision_by_snapshot.get(review_case.snapshot_id, 0),
                    review_case.id,
                ),
                default=None,
            )
            if latest_superseded_case is not None:
                latest_superseded_case_id = latest_superseded_case.id
        for review_case in submission.review_cases:
            revision_number = revision_by_snapshot.get(review_case.snapshot_id, 1)
            superseding_revision = next(
                (
                    item.revision_number
                    for item in submission.snapshots
                    if item.revision_number > revision_number
                ),
                None,
            )
            for comment in review_case.comments:
                is_current_action = bool(
                    not comment.is_resolved
                    and review_case.id == submission.current_review_case_id
                    and submission.status != SubmissionStatus.CLOSED
                )
                if comment.is_resolved:
                    disposition = SubmissionWorkspaceFeedbackDisposition.RESOLVED
                elif is_current_action:
                    disposition = SubmissionWorkspaceFeedbackDisposition.CURRENT_ACTION
                elif (
                    review_case.id == latest_superseded_case_id
                    and review_case.decision == ReviewDecision.SUPERSEDED
                ):
                    disposition = SubmissionWorkspaceFeedbackDisposition.AWAITING_RECHECK
                else:
                    disposition = SubmissionWorkspaceFeedbackDisposition.HISTORICAL
                feedback.append(
                    SubmissionWorkspaceFeedbackItem(
                        id=comment.id,
                        case_id=review_case.id,
                        snapshot_id=review_case.snapshot_id,
                        revision_number=revision_number,
                        severity=comment.severity,
                        target_area=comment.target_area,
                        target_ref=comment.target_ref,
                        body=comment.body,
                        is_resolved=bool(comment.is_resolved),
                        disposition=disposition,
                        actionable=is_current_action,
                        superseded_by_revision=(
                            superseding_revision
                            if disposition
                            == SubmissionWorkspaceFeedbackDisposition.AWAITING_RECHECK
                            else None
                        ),
                        created_at=comment.created_at,
                        updated_at=comment.updated_at,
                        thread=thread_by_comment.get(comment.id),
                    )
                )
        feedback.sort(key=lambda item: (item.is_resolved, -item.id))

        for revision in reversed(submission.snapshots):
            review_case = case_by_snapshot.get(revision.id)
            revisions.append(
                SubmissionWorkspaceRevision(
                    snapshot=revision,
                    review_status=review_case.status if review_case else None,
                    decision=review_case.decision if review_case else None,
                    decision_summary=review_case.decision_summary if review_case else None,
                    unresolved_feedback_count=(
                        sum(not bool(comment.is_resolved) for comment in review_case.comments)
                        if review_case
                        else 0
                    ),
                )
            )

        checks = matrix.checks if matrix is not None else []
        automatic_attention_count = sum(
            check.conclusion
            in {
                ReviewCheckConclusion.FAILED,
                ReviewCheckConclusion.ERROR,
                ReviewCheckConclusion.STALE,
            }
            for check in checks
        )
        automatic_author_action_count = sum(
            check.required
            and (
                (
                    check.conclusion == ReviewCheckConclusion.FAILED
                    and is_author_action_diagnostic(check.diagnostic_code)
                )
                or (
                    check.conclusion == ReviewCheckConclusion.ERROR
                    and is_author_action_diagnostic(check.diagnostic_code)
                )
            )
            for check in checks
        )
        unresolved_feedback_count = sum(not item.is_resolved for item in feedback)
        progress = getattr(submission, "review_progress", None)
        next_actor = progress.next_actor.value if progress is not None else ReviewProgressActor.NONE.value
        current_case_unresolved_count = (
            sum(
                not bool(comment.is_resolved)
                for comment in submission.current_review_case.comments
            )
            if submission.current_review_case is not None
            else 0
        )
        action_count = (
            automatic_author_action_count + current_case_unresolved_count
            if next_actor == ReviewProgressActor.AUTHOR.value
            else 0
        )
        automatic_action_count = (
            automatic_author_action_count
            if next_actor == ReviewProgressActor.AUTHOR.value
            else 0
        )
        current_feedback_action_count = (
            current_case_unresolved_count
            if next_actor == ReviewProgressActor.AUTHOR.value
            else 0
        )
        current_revision = snapshot.revision_number if snapshot is not None else 1
        groups = self._activity_groups(timeline)
        last_meaningful_at = next(
            (
                group.ended_at
                for group in groups
                if group.importance == SubmissionWorkspaceActivityImportance.IMPORTANT
            ),
            submission.updated_at,
        )
        oldest_activity = (
            min(timeline, key=self.timeline_service.sort_key)
            if timeline
            else None
        )
        activity_cursor = (
            self.timeline_service.encode_cursor(oldest_activity)
            if has_older_activity and oldest_activity is not None
            else None
        )
        return SubmissionWorkspace(
            submission=submission,
            overview=SubmissionWorkspaceOverview(
                action_required=next_actor == ReviewProgressActor.AUTHOR.value,
                action_count=action_count,
                automatic_action_count=automatic_action_count,
                current_feedback_action_count=current_feedback_action_count,
                automatic_attention_count=automatic_attention_count,
                unresolved_feedback_count=unresolved_feedback_count,
                current_revision=current_revision,
                next_actor=next_actor,
                last_meaningful_at=last_meaningful_at,
            ),
            automated_review=SubmissionWorkspaceAutomatedReview(
                matrix=matrix,
                evidence=evidence,
                finding_diff=finding_diff,
            ),
            feedback=feedback,
            revisions=revisions,
            activity=SubmissionWorkspaceActivity(
                raw_count=len(timeline),
                total_raw_count=total_activity_count,
                has_more=has_older_activity,
                next_cursor=activity_cursor,
                groups=groups,
            ),
        )

    @staticmethod
    def _importance(kind):
        if kind.value in {"check_queued", "check_started"}:
            return SubmissionWorkspaceActivityImportance.TECHNICAL
        return SubmissionWorkspaceActivityImportance.IMPORTANT

    @classmethod
    def _activity_groups(
        cls,
        timeline: list[ReviewTimelineItem],
    ) -> list[SubmissionWorkspaceActivityGroup]:
        collapsible = {
            ReviewTimelineKind.CHECK_QUEUED,
            ReviewTimelineKind.CHECK_STARTED,
            ReviewTimelineKind.CHECK_COMPLETED,
            ReviewTimelineKind.CHECK_FAILED,
        }
        grouped_items: list[list[ReviewTimelineItem]] = []
        active_segments: dict[
            tuple[object, ...], tuple[tuple[object, ...], int]
        ] = {}
        for item in timeline:
            if item.kind not in collapsible:
                grouped_items.append([item])
                continue
            stream_key = (
                item.kind,
                item.snapshot_id,
                item.check_id,
                item.actor_role,
                item.next_actor,
            )
            result_signature = (item.outcome, item.finding_count)
            active = active_segments.get(stream_key)
            if active is not None and active[0] == result_signature:
                grouped_items[active[1]].append(item)
                continue
            grouped_items.append([item])
            active_segments[stream_key] = (result_signature, len(grouped_items) - 1)

        groups = []
        for items in grouped_items:
            newest = max(items, key=lambda item: (item.occurred_at, item.id))
            oldest = min(items, key=lambda item: (item.occurred_at, item.id))
            group_id = newest.id
            if len(items) > 1:
                group_id = f"group:{oldest.id}:{newest.id}"
            groups.append(
                SubmissionWorkspaceActivityGroup(
                    id=group_id,
                    importance=cls._importance(newest.kind),
                    kind=newest.kind,
                    actor_role=newest.actor_role,
                    started_at=oldest.occurred_at,
                    ended_at=newest.occurred_at,
                    raw_count=len(items),
                    items=items,
                )
            )
        groups.sort(key=lambda group: (group.ended_at, group.id), reverse=True)
        return groups


submission_workspace_service = SubmissionWorkspaceService()
