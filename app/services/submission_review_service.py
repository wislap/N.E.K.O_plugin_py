from __future__ import annotations

import asyncio
import enum
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, desc, func, inspect as sa_inspect, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.time import utc_now
from app.i18n import tr
from app.models.plugin import Plugin, PluginStatus
from app.models.plugin_submission import (
    PluginReviewCase,
    PluginReviewComment,
    PluginReviewEvent,
    PluginSubmission,
    PluginSubmissionSnapshot,
    ReviewCaseStatus,
    ReviewCommentSeverity,
    ReviewDecision,
    ReviewEventType,
    SubmissionStatus,
)
from app.models.user import User
from app.models.zone import Zone
from app.schemas.plugin_submission import (
    MAX_SUBMISSION_CONTENT_TOTAL_CHARS,
    ReviewCommentCreate,
    ReviewCommentUpdate,
    ReviewCounts,
    ReviewProgress,
    ReviewProgressActor,
    ReviewProgressAutomatedCheck,
    ReviewResponsibility,
    ReviewTerminalKind,
    SubmissionContent,
    SubmissionDraftCreate,
    SubmissionDraftUpdate,
    SubmissionRevisionCreate,
    validate_submission_content_total,
)
from app.schemas.review_check import (
    ReviewCheckConclusion,
    ReviewCheckExecutionState,
    ReviewCheckMatrix,
    ReviewCheckRow,
)
from app.services.repository_target_resolver import (
    GitHubRepositoryTargetResolver,
    VerifiedRepositoryTarget,
    repository_target_resolver,
)
from app.services.review_approval_policy import (
    ReviewApprovalPolicy,
    is_degraded_plugin_verification,
    review_approval_policy,
)
from app.services.review_check_matrix import (
    EVIDENCE_CONTRACT_DIAGNOSTICS,
    is_author_action_diagnostic,
    ReviewCheckMatrixService,
    review_check_matrix_service,
)
from app.services.conversation_surface_service import conversation_surface_service
from app.services.review_comment_summary import summarize_review_comments
from app.services.review_job_service import ReviewJobService
from app.services.review_notification_service import (
    ReviewNotificationService,
    review_notification_service,
)
from app.services.transactions import commit_or_rollback
from app.utils.plugin_validator import (
    PluginValidator,
    parse_github_repository,
    validate_github_repository_icon_url,
    validate_plugin_repo,
)


class ReviewSubmissionScope(str, enum.Enum):
    OPEN = "open"
    ARCHIVE = "archive"


@dataclass(frozen=True)
class SubmissionFilters:
    q: str | None = None
    status: SubmissionStatus | None = None
    decision: ReviewDecision | None = None
    severity: ReviewCommentSeverity | None = None
    unresolved_only: bool = False
    scope: ReviewSubmissionScope | None = None
    responsibility: ReviewResponsibility | None = None
    terminal_kind: ReviewTerminalKind | None = None


@dataclass
class SubmissionPage:
    items: list[PluginSubmission]
    total: int
    page: int
    page_size: int
    total_pages: int
    has_next: bool
    has_prev: bool
    facets: dict[str, int]


class OpenSubmissionExistsError(ValueError):
    def __init__(self, submission_id: int):
        self.submission_id = submission_id
        super().__init__(
            f"该 GitHub 仓库已有未关闭的插件申请 #{submission_id}，请在原申请中提交更新"
        )


class StaleSubmissionRevisionError(ValueError):
    pass


class ConcurrentSubmissionTransitionError(ValueError):
    pass


class SubmissionPayloadTooLargeError(ValueError):
    max_chars = MAX_SUBMISSION_CONTENT_TOTAL_CHARS


def _validate_payload_content_total(
    content: SubmissionContent,
) -> None:
    try:
        validate_submission_content_total(content)
    except ValueError as error:
        raise SubmissionPayloadTooLargeError(str(error)) from error


def _merge_submission_content(
    base: PluginSubmissionSnapshot,
    data: SubmissionDraftUpdate,
    *,
    preserve_explicit_description_null: bool,
) -> SubmissionContent:
    description_supplied = (
        "description" in data.model_fields_set
        if preserve_explicit_description_null
        else data.description is not None
    )
    content = SubmissionContent(
        description=data.description if description_supplied else base.description,
        tags=data.tags if data.tags is not None else list(base.tags or []),
        metadata=(
            data.metadata
            if data.metadata is not None
            else dict(base.snapshot_metadata or {})
        ),
    )
    _validate_payload_content_total(content)
    return content


class SubmissionReviewService:
    """GitHub-centered plugin submission and review workspace contract."""

    load_options = (
        selectinload(PluginSubmission.author),
        selectinload(PluginSubmission.current_snapshot),
        selectinload(PluginSubmission.current_review_case).selectinload(PluginReviewCase.comments),
        selectinload(PluginSubmission.snapshots),
        selectinload(PluginSubmission.review_cases).selectinload(PluginReviewCase.comments),
    )

    def __init__(
        self,
        *,
        target_resolver: GitHubRepositoryTargetResolver = repository_target_resolver,
        review_job_service: ReviewJobService | None = None,
        approval_policy: ReviewApprovalPolicy = review_approval_policy,
        auto_enqueue_on_submit: bool | None = None,
        check_matrix_service: ReviewCheckMatrixService = review_check_matrix_service,
        notification_service: ReviewNotificationService = review_notification_service,
    ):
        self.repository_target_resolver = target_resolver
        self.review_job_service = review_job_service or ReviewJobService()
        self.approval_policy = approval_policy
        self.check_matrix_service = check_matrix_service
        self.notification_service = notification_service
        # Repository identity changes are low volume. Serializing each
        # check-and-write section preserves one open submission per author and
        # repository in this single Market backend process.
        self._repository_identity_lock = asyncio.Lock()
        self.auto_enqueue_on_submit = (
            settings.REVIEW_AUTO_ENQUEUE_ON_SUBMIT
            if auto_enqueue_on_submit is None
            else auto_enqueue_on_submit
        )

    async def create_draft(
        self,
        db: AsyncSession,
        *,
        author_id: int,
        data: SubmissionDraftCreate,
    ) -> PluginSubmission:
        self._validate_repo(data.repo_url)
        self._validate_slug_matches_repo(data.repo_url, data.plugin_slug)
        self._validate_icon_url(data.icon_url, data.repo_url)
        async with self._serialized_repository_write(db):
            await self._ensure_repository_available(
                db,
                author_id=author_id,
                repo_url=data.repo_url,
            )
            submission = PluginSubmission(author_id=author_id, status=SubmissionStatus.DRAFT)
            db.add(submission)
            await db.flush()
            snapshot = self._build_snapshot(submission.id, 1, data)
            db.add(snapshot)
            await db.flush()
            submission.current_snapshot_id = snapshot.id
            self._add_event(
                db,
                submission_id=submission.id,
                actor_id=author_id,
                event_type=ReviewEventType.DRAFT_CREATED,
                payload={"snapshot_id": snapshot.id},
            )
        return await self._reload_submission(db, submission.id)

    async def update_draft(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        data: SubmissionDraftUpdate,
    ) -> PluginSubmission:
        if submission.status != SubmissionStatus.DRAFT:
            raise ConcurrentSubmissionTransitionError(
                tr('api.auto.submission_review_service.theApplicationStatusHasChangedOnlyTheDraft')
            )
        base = submission.current_snapshot
        if base is None:
            raise ValueError(tr('api.auto.submission_review_service.applicationIsMissingCurrentSnapshot5'))

        content = _merge_submission_content(
            base,
            data,
            preserve_explicit_description_null=False,
        )

        merged = SubmissionDraftCreate(
            repo_url=data.repo_url if data.repo_url is not None else base.repo_url,
            plugin_name=data.plugin_name if data.plugin_name is not None else base.plugin_name,
            plugin_slug=data.plugin_slug if data.plugin_slug is not None else base.plugin_slug,
            description=content.description,
            short_description=data.short_description if data.short_description is not None else base.short_description,
            icon_url=(data.icon_url if "icon_url" in data.model_fields_set else base.icon_url),
            zone_slug=data.zone_slug if data.zone_slug is not None else base.zone_slug,
            tags=content.tags,
            submitted_ref=data.submitted_ref if data.submitted_ref is not None else base.submitted_ref,
            resolved_commit=data.resolved_commit if data.resolved_commit is not None else base.resolved_commit,
            commit_url=base.commit_url,
            license_name=data.license_name if data.license_name is not None else base.license_name,
            metadata=content.metadata,
        )
        self._validate_repo(merged.repo_url)
        self._validate_slug_matches_repo(merged.repo_url, merged.plugin_slug)
        self._validate_icon_url(merged.icon_url, merged.repo_url)

        next_revision = len(submission.snapshots or []) + 1
        try:
            async with self._serialized_repository_write(db):
                await self._ensure_repository_available(
                    db,
                    author_id=submission.author_id,
                    repo_url=merged.repo_url,
                    exclude_submission_id=submission.id,
                )
                snapshot = self._build_snapshot(submission.id, next_revision, merged)
                db.add(snapshot)
                await db.flush()
                claim = await db.execute(
                    update(PluginSubmission)
                    .where(
                        PluginSubmission.id == submission.id,
                        PluginSubmission.status == SubmissionStatus.DRAFT,
                        PluginSubmission.current_snapshot_id == base.id,
                        PluginSubmission.current_review_case_id
                        == submission.current_review_case_id,
                    )
                    .values(current_snapshot_id=snapshot.id, updated_at=utc_now())
                    .execution_options(synchronize_session=False)
                )
                if claim.rowcount != 1:
                    raise ConcurrentSubmissionTransitionError(
                        tr('api.auto.submission_review_service.theApplicationStatusOrDraftVersionHasChanged2')
                    )
                self._add_event(
                    db,
                    submission_id=submission.id,
                    actor_id=actor_id,
                    event_type=ReviewEventType.DRAFT_UPDATED,
                    payload={"snapshot_id": snapshot.id, "revision_number": next_revision},
                )
        except IntegrityError as error:
            raise ConcurrentSubmissionTransitionError(
                tr('api.auto.submission_review_service.theApplicationStatusOrDraftVersionHasChanged2')
            ) from error
        return await self._reload_submission(db, submission.id)

    async def create_revision(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        data: SubmissionRevisionCreate,
    ) -> PluginSubmission:
        if submission.status == SubmissionStatus.CLOSED:
            raise StaleSubmissionRevisionError(
                tr('api.auto.submission_review_service.theApplicationStatusHasChangedAndUpdatesCannot')
            )
        if submission.current_snapshot is None:
            raise ValueError(tr('api.auto.submission_review_service.applicationIsMissingCurrentSnapshot5'))
        if data.base_snapshot_id != submission.current_snapshot_id:
            raise StaleSubmissionRevisionError(
                tr('api.auto.submission_review_service.theApplicationHasBeenUpdatedPleaseRefreshAnd2')
            )

        base = submission.current_snapshot
        supplied = data.model_fields_set
        content = _merge_submission_content(
            base,
            data,
            preserve_explicit_description_null=True,
        )

        merged = SubmissionDraftCreate(
            repo_url=data.repo_url if data.repo_url is not None else base.repo_url,
            plugin_name=data.plugin_name if data.plugin_name is not None else base.plugin_name,
            plugin_slug=data.plugin_slug if data.plugin_slug is not None else base.plugin_slug,
            description=content.description,
            short_description=(
                data.short_description
                if "short_description" in supplied
                else base.short_description
            ),
            icon_url=data.icon_url if "icon_url" in supplied else base.icon_url,
            zone_slug=data.zone_slug if "zone_slug" in supplied else base.zone_slug,
            tags=content.tags,
            submitted_ref=data.submitted_ref if data.submitted_ref is not None else base.submitted_ref,
            resolved_commit=data.resolved_commit if data.resolved_commit is not None else base.resolved_commit,
            commit_url=base.commit_url,
            license_name=(
                data.license_name if "license_name" in supplied else base.license_name
            ),
            metadata=content.metadata,
        )
        self._validate_repo(merged.repo_url)
        self._validate_slug_matches_repo(merged.repo_url, merged.plugin_slug)
        self._validate_icon_url(merged.icon_url, merged.repo_url)

        repository_target_requested = (
            (data.repo_url is not None and data.repo_url != base.repo_url)
            or (
                data.submitted_ref is not None
                and data.submitted_ref != base.submitted_ref
            )
            or (
                data.resolved_commit is not None
                and data.resolved_commit.lower()
                != (base.resolved_commit or "").lower()
            )
        )
        if repository_target_requested:
            target = await self.repository_target_resolver.resolve(
                merged.repo_url,
                submitted_ref=merged.submitted_ref,
                claimed_commit=data.resolved_commit,
            )
            merged = self._apply_verified_target(merged, target)

        if not self._revision_differs(base, merged):
            raise ValueError(tr('api.auto.submission_review_service.revisionDoesNotContainAnyActualChanges'))

        base_repo = self._parse_github_repo(base.repo_url)
        merged_repo = self._parse_github_repo(merged.repo_url)
        code_target_changed = (
            tuple(value.lower() if value else None for value in base_repo)
            != tuple(value.lower() if value else None for value in merged_repo)
            or (base.resolved_commit or "").lower()
            != (merged.resolved_commit or "").lower()
        )

        next_revision = len(submission.snapshots or []) + 1
        previous_case_id = submission.current_review_case_id
        async with self._serialized_repository_write(db):
            await self._ensure_repository_available(
                db,
                author_id=submission.author_id,
                repo_url=merged.repo_url,
                exclude_submission_id=submission.id,
            )
            snapshot = self._build_snapshot(submission.id, next_revision, merged)
            db.add(snapshot)
            try:
                await db.flush()
            except IntegrityError as error:
                raise StaleSubmissionRevisionError(
                    tr('api.auto.submission_review_service.theApplicationHasBeenUpdatedPleaseRefreshAnd2')
                ) from error

            transitioned_at = utc_now()
            if (
                submission.current_review_case is not None
                and submission.current_review_case.status == ReviewCaseStatus.OPEN
            ):
                await self._claim_open_case(
                    db,
                    review_case=submission.current_review_case,
                    decision=ReviewDecision.SUPERSEDED,
                    actor_id=actor_id,
                    summary=data.note or "用户提交了新的更新快照",
                    closed_at=transitioned_at,
                )
            claim = await db.execute(
                update(PluginSubmission)
                .where(
                    PluginSubmission.id == submission.id,
                    PluginSubmission.status == submission.status,
                    PluginSubmission.status != SubmissionStatus.CLOSED,
                    PluginSubmission.current_snapshot_id == base.id,
                    PluginSubmission.current_review_case_id == previous_case_id,
                )
                .values(
                    current_snapshot_id=snapshot.id,
                    current_review_case_id=None,
                    status=SubmissionStatus.SUBMITTED,
                    decision=None,
                    closed_at=None,
                    updated_at=transitioned_at,
                )
                .execution_options(synchronize_session=False)
            )
            if claim.rowcount != 1:
                raise StaleSubmissionRevisionError(
                    tr('api.auto.submission_review_service.theApplicationStatusHasChangedPleaseRefreshAnd2')
                )

            review_job = None
            # A code-target Revision is not complete until the new immutable
            # commit has its own check job. Metadata-only revisions deliberately
            # reuse commit-bound evidence and do not enqueue.
            if code_target_changed:
                review_job = await self.review_job_service.stage_enqueue(
                    db,
                    snapshot=snapshot,
                    requested_by=actor_id,
                )

            self._add_event(
                db,
                submission_id=submission.id,
                case_id=previous_case_id,
                actor_id=actor_id,
                event_type=ReviewEventType.DRAFT_UPDATED,
                payload={
                    "note": data.note,
                    "snapshot_id": snapshot.id,
                    "revision_number": next_revision,
                    "previous_case_id": previous_case_id,
                    "review_job_id": review_job.id if review_job else None,
                },
            )
        return await self._reload_submission(db, submission.id)

    async def submit(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        note: str | None = None,
    ) -> PluginSubmission:
        if submission.status != SubmissionStatus.DRAFT:
            raise ConcurrentSubmissionTransitionError(
                tr('api.auto.submission_review_service.theApplicationStatusHasChangedAndOnlyThe')
            )
        if submission.current_snapshot is None:
            raise ValueError(tr('api.auto.submission_review_service.applicationMissingSubmissionSnapshot'))
        snap = submission.current_snapshot
        self._validate_repo(snap.repo_url)
        self._validate_slug_matches_repo(snap.repo_url, snap.plugin_slug)
        target = await self.repository_target_resolver.resolve(
            snap.repo_url,
            submitted_ref=snap.submitted_ref,
            claimed_commit=snap.resolved_commit,
        )
        async with commit_or_rollback(db):
            transitioned_at = utc_now()
            claim = await db.execute(
                update(PluginSubmission)
                .where(
                    PluginSubmission.id == submission.id,
                    PluginSubmission.status == SubmissionStatus.DRAFT,
                    PluginSubmission.current_snapshot_id == submission.current_snapshot_id,
                    PluginSubmission.current_review_case_id == submission.current_review_case_id,
                )
                .values(
                    status=SubmissionStatus.SUBMITTED,
                    submitted_at=transitioned_at,
                    updated_at=transitioned_at,
                )
                .execution_options(synchronize_session=False)
            )
            if claim.rowcount != 1:
                raise ConcurrentSubmissionTransitionError(
                    tr('api.auto.submission_review_service.theApplicationStatusHasChangedPleaseRefreshAnd4')
                )
            review_job = None
            self._apply_target_to_snapshot(snap, target)
            if self.auto_enqueue_on_submit:
                review_job = await self.review_job_service.stage_enqueue(
                    db,
                    snapshot=snap,
                    requested_by=actor_id,
                )
            self._add_event(
                db,
                submission_id=submission.id,
                actor_id=actor_id,
                event_type=ReviewEventType.SUBMITTED,
                payload={
                    "note": note,
                    "snapshot_id": submission.current_snapshot_id,
                    "review_job_id": review_job.id if review_job else None,
                },
            )
        return await self._reload_submission(db, submission.id)

    async def start_review(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        reviewer_id: int,
        note: str | None = None,
    ) -> PluginSubmission:
        if submission.status == SubmissionStatus.CLOSED:
            raise ConcurrentSubmissionTransitionError(
                tr('api.auto.submission_review_service.theApplicationStatusHasChangedAndTheReview')
            )
        if submission.status not in {
            SubmissionStatus.SUBMITTED,
            SubmissionStatus.IN_REVIEW,
        }:
            raise ValueError(tr('api.auto.submission_review_service.onlySubmittedApplicationsCanBeReviewed'))
        if submission.current_snapshot_id is None:
            raise ValueError(tr('api.auto.submission_review_service.applicationIsMissingCurrentSnapshot5'))
        if submission.current_review_case and submission.current_review_case.status == ReviewCaseStatus.OPEN:
            self._require_current_case_snapshot(
                submission,
                submission.current_review_case,
            )
            return submission

        async with commit_or_rollback(db):
            snapshot_id = submission.current_snapshot_id
            review_case = PluginReviewCase(
                submission_id=submission.id,
                snapshot_id=snapshot_id,
                status=ReviewCaseStatus.OPEN,
                opened_by=reviewer_id,
                opened_at=utc_now(),
            )
            db.add(review_case)
            await db.flush()
            transitioned_at = utc_now()
            claim = await db.execute(
                update(PluginSubmission)
                .where(
                    PluginSubmission.id == submission.id,
                    PluginSubmission.status.in_(
                        [SubmissionStatus.SUBMITTED, SubmissionStatus.IN_REVIEW]
                    ),
                    PluginSubmission.current_snapshot_id == snapshot_id,
                    PluginSubmission.current_review_case_id.is_(None),
                )
                .values(
                    status=SubmissionStatus.IN_REVIEW,
                    current_review_case_id=review_case.id,
                    updated_at=transitioned_at,
                )
                .execution_options(synchronize_session=False)
            )
            if claim.rowcount != 1:
                raise ConcurrentSubmissionTransitionError(
                    tr('api.auto.submission_review_service.theApplicationStatusOrSnapshotHasChangedPlease')
                )
            self._add_event(
                db,
                submission_id=submission.id,
                case_id=review_case.id,
                actor_id=reviewer_id,
                event_type=ReviewEventType.REVIEW_STARTED,
                payload={"note": note, "snapshot_id": snapshot_id},
            )
            await self.notification_service.review_started(
                db,
                submission=submission,
                reviewer_id=reviewer_id,
                case_id=review_case.id,
            )
        return await self._reload_submission(db, submission.id)

    async def add_comment(
        self,
        db: AsyncSession,
        *,
        review_case: PluginReviewCase,
        actor_id: int,
        data: ReviewCommentCreate,
    ) -> PluginReviewComment:
        self._require_open_case(review_case)
        async with commit_or_rollback(db):
            await self._claim_open_case(db, review_case=review_case)
            comment = PluginReviewComment(
                case_id=review_case.id,
                author_id=actor_id,
                severity=data.severity,
                target_area=data.target_area,
                target_ref=data.target_ref,
                body=data.body,
                is_resolved=False,
            )
            db.add(comment)
            await db.flush()
            self._add_event(
                db,
                submission_id=review_case.submission_id,
                case_id=review_case.id,
                actor_id=actor_id,
                event_type=ReviewEventType.COMMENTED,
                payload={"comment_id": comment.id, "severity": data.severity.value},
            )
            await self.notification_service.comment_added(
                db,
                submission_id=review_case.submission_id,
                actor_id=actor_id,
                comment_id=comment.id,
            )
        await db.refresh(comment)
        return comment

    async def update_comment(
        self,
        db: AsyncSession,
        *,
        comment: PluginReviewComment,
        actor_id: int,
        data: ReviewCommentUpdate,
    ) -> PluginReviewComment:
        review_case = await self.get_case(db, comment.case_id)
        if review_case is None:
            raise ValueError(tr('api.auto.submission_review_service.theReviewCaseDoesNotExist2'))
        self._require_open_case(review_case)
        async with commit_or_rollback(db):
            await self._claim_open_case(db, review_case=review_case)
            if data.severity is not None:
                comment.severity = data.severity
            if data.target_area is not None:
                comment.target_area = data.target_area
            if data.target_ref is not None:
                comment.target_ref = data.target_ref
            if data.body is not None:
                comment.body = data.body
            comment.updated_at = utc_now()
            event = self._add_event(
                db,
                submission_id=review_case.submission_id,
                case_id=review_case.id,
                actor_id=actor_id,
                event_type=ReviewEventType.COMMENT_UPDATED,
                payload={
                    "comment_id": comment.id,
                    "severity": comment.severity.value,
                },
            )
            await db.flush()
            await self.notification_service.comment_updated(
                db,
                submission_id=review_case.submission_id,
                actor_id=actor_id,
                comment_id=comment.id,
                event_id=event.id,
            )
        await db.refresh(comment)
        return comment

    async def set_comment_resolved(
        self,
        db: AsyncSession,
        *,
        comment: PluginReviewComment,
        actor_id: int,
        resolved: bool,
    ) -> PluginReviewComment:
        review_case = await self.get_case(db, comment.case_id)
        if review_case is None:
            raise ValueError(tr('api.auto.submission_review_service.theReviewCaseDoesNotExist2'))
        self._require_open_case(review_case)
        if comment.is_resolved is resolved:
            return comment
        async with commit_or_rollback(db):
            await self._claim_open_case(db, review_case=review_case)
            comment.is_resolved = resolved
            comment.resolved_by = actor_id if resolved else None
            comment.resolved_at = utc_now() if resolved else None
            comment.updated_at = utc_now()
            event = self._add_event(
                db,
                submission_id=review_case.submission_id,
                case_id=review_case.id,
                actor_id=actor_id,
                event_type=ReviewEventType.COMMENT_RESOLVED if resolved else ReviewEventType.COMMENT_REOPENED,
                payload={
                    "comment_id": comment.id,
                    "severity": comment.severity.value,
                },
            )
            if not resolved:
                await db.flush()
                await self.notification_service.comment_reopened(
                    db,
                    submission_id=review_case.submission_id,
                    actor_id=actor_id,
                    comment_id=comment.id,
                    event_id=event.id,
                )
        await db.refresh(comment)
        return comment

    async def approve_case(
        self,
        db: AsyncSession,
        *,
        review_case: PluginReviewCase,
        actor_id: int,
        summary: str | None = None,
        force: bool = False,
    ) -> PluginSubmission:
        self._require_open_case(review_case)
        submission = await self.get_submission(db, review_case.submission_id)
        if submission is None or submission.current_snapshot is None:
            raise ValueError(tr('api.auto.submission_review_service.requestDoesNotExistOrIsMissingSnapshot'))
        self._require_current_case_snapshot(submission, review_case)
        async with commit_or_rollback(db):
            gate = await self.approval_policy.evaluate(
                db,
                submission=submission,
                review_case=review_case,
            )
            if not gate.can_approve:
                if not (force and gate.override_allowed):
                    raise ValueError(
                        "；".join(blocker.message for blocker in gate.blockers)
                    )
                if not summary or not summary.strip():
                    raise ValueError(tr('api.auto.submission_review_service.aSummaryOfTheReviewConclusionMustBe'))
            closed_at = utc_now()
            await self._claim_open_case(
                db,
                review_case=review_case,
                decision=ReviewDecision.APPROVED,
                actor_id=actor_id,
                summary=summary,
                closed_at=closed_at,
            )
            await self._claim_terminal_submission(
                db,
                submission=submission,
                review_case=review_case,
                decision=ReviewDecision.APPROVED,
                closed_at=closed_at,
            )
            await self.approval_policy.lock_active_waiver_for_approval(db, gate)
            plugin = await self._ensure_approved_plugin(db, submission)
            submission.plugin_id = plugin.id
            self._add_event(
                db,
                submission_id=submission.id,
                case_id=review_case.id,
                actor_id=actor_id,
                event_type=ReviewEventType.APPROVED,
                payload={
                    "summary": summary,
                    "plugin_id": plugin.id,
                    "override": force and gate.override_allowed,
                    "overridden_blockers": [
                        blocker.code for blocker in gate.blockers
                    ]
                    if force and gate.override_allowed
                    else [],
                },
            )
            await self.notification_service.concluded(
                db,
                submission=submission,
                actor_id=actor_id,
                case_id=review_case.id,
                decision=ReviewDecision.APPROVED,
            )
        return await self._reload_submission(db, submission.id)

    async def reject_case(
        self,
        db: AsyncSession,
        *,
        review_case: PluginReviewCase,
        actor_id: int,
        summary: str | None = None,
    ) -> PluginSubmission:
        return await self._close_case(
            db,
            review_case=review_case,
            actor_id=actor_id,
            decision=ReviewDecision.REJECTED,
            event_type=ReviewEventType.REJECTED,
            summary=summary,
        )

    async def close_case(
        self,
        db: AsyncSession,
        *,
        review_case: PluginReviewCase,
        actor_id: int,
        summary: str | None = None,
    ) -> PluginSubmission:
        return await self._close_case(
            db,
            review_case=review_case,
            actor_id=actor_id,
            decision=ReviewDecision.CANCELED,
            event_type=ReviewEventType.CLOSED,
            summary=summary,
        )

    async def reopen_case(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        note: str | None = None,
    ) -> PluginSubmission:
        if submission.status != SubmissionStatus.CLOSED:
            raise ValueError(tr('api.auto.submission_review_service.onlyClosedApplicationsCanBeReopened'))
        if submission.current_snapshot_id is None:
            raise ValueError(tr('api.auto.submission_review_service.applicationIsMissingCurrentSnapshot5'))
        async with commit_or_rollback(db):
            review_case = PluginReviewCase(
                submission_id=submission.id,
                snapshot_id=submission.current_snapshot_id,
                status=ReviewCaseStatus.OPEN,
                opened_by=actor_id,
                opened_at=utc_now(),
            )
            db.add(review_case)
            await db.flush()
            submission.status = SubmissionStatus.IN_REVIEW
            submission.decision = None
            submission.current_review_case_id = review_case.id
            submission.closed_at = None
            submission.updated_at = utc_now()
            self._add_event(
                db,
                submission_id=submission.id,
                case_id=review_case.id,
                actor_id=actor_id,
                event_type=ReviewEventType.REOPENED,
                payload={"note": note},
            )
            await self.notification_service.review_started(
                db,
                submission=submission,
                reviewer_id=actor_id,
                case_id=review_case.id,
            )
        return await self._reload_submission(db, submission.id)

    async def withdraw(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor_id: int,
        note: str | None = None,
    ) -> PluginSubmission:
        if submission.status == SubmissionStatus.CLOSED:
            raise ConcurrentSubmissionTransitionError(
                tr('api.auto.submission_review_service.theApplicationStatusHasChangedAndClosedApplications')
            )
        review_case = submission.current_review_case
        if (
            review_case is not None
            and review_case.status == ReviewCaseStatus.OPEN
        ):
            self._require_current_case_snapshot(submission, review_case)
        async with commit_or_rollback(db):
            closed_at = utc_now()
            if review_case is not None and review_case.status == ReviewCaseStatus.OPEN:
                await self._claim_open_case(
                    db,
                    review_case=review_case,
                    decision=ReviewDecision.CANCELED,
                    actor_id=actor_id,
                    summary=note,
                    closed_at=closed_at,
                )
            claim = await db.execute(
                update(PluginSubmission)
                .where(
                    PluginSubmission.id == submission.id,
                    PluginSubmission.status == submission.status,
                    PluginSubmission.status != SubmissionStatus.CLOSED,
                    PluginSubmission.current_snapshot_id
                    == submission.current_snapshot_id,
                    PluginSubmission.current_review_case_id
                    == submission.current_review_case_id,
                )
                .values(
                    status=SubmissionStatus.CLOSED,
                    decision=ReviewDecision.CANCELED,
                    closed_at=closed_at,
                    updated_at=closed_at,
                )
                .execution_options(synchronize_session=False)
            )
            if claim.rowcount != 1:
                raise ConcurrentSubmissionTransitionError(
                    tr('api.auto.submission_review_service.theApplicationStatusHasChangedPleaseRefreshAnd4')
                )
            self._add_event(
                db,
                submission_id=submission.id,
                case_id=submission.current_review_case_id,
                actor_id=actor_id,
                event_type=ReviewEventType.WITHDRAWN,
                payload={"note": note},
            )
        return await self._reload_submission(db, submission.id)

    async def list_submissions(
        self,
        db: AsyncSession,
        *,
        filters: SubmissionFilters,
        page: int = 1,
        page_size: int = 20,
        author_id: int | None = None,
    ) -> SubmissionPage:
        query = select(PluginSubmission)
        count_query = select(func.count(PluginSubmission.id))
        conditions = []
        if author_id is not None:
            conditions.append(PluginSubmission.author_id == author_id)
        if filters.scope == ReviewSubmissionScope.OPEN:
            conditions.append(
                PluginSubmission.status.in_(
                    (SubmissionStatus.SUBMITTED, SubmissionStatus.IN_REVIEW)
                )
            )
        elif filters.scope == ReviewSubmissionScope.ARCHIVE:
            conditions.append(PluginSubmission.status == SubmissionStatus.CLOSED)
        if filters.status is not None:
            conditions.append(PluginSubmission.status == filters.status)
        if filters.decision is not None:
            conditions.append(PluginSubmission.decision == filters.decision)
        if filters.q:
            query = query.join(
                PluginSubmissionSnapshot,
                PluginSubmission.current_snapshot_id == PluginSubmissionSnapshot.id,
            )
            count_query = count_query.join(
                PluginSubmissionSnapshot,
                PluginSubmission.current_snapshot_id == PluginSubmissionSnapshot.id,
            )
            like = f"%{filters.q}%"
            conditions.append(
                or_(
                    PluginSubmissionSnapshot.plugin_name.ilike(like),
                    PluginSubmissionSnapshot.plugin_slug.ilike(like),
                    PluginSubmissionSnapshot.repo_url.ilike(like),
                )
            )
        if filters.severity is not None or filters.unresolved_only:
            query = query.join(PluginReviewCase, PluginSubmission.current_review_case_id == PluginReviewCase.id)
            query = query.join(PluginReviewComment, PluginReviewComment.case_id == PluginReviewCase.id)
            count_query = count_query.join(PluginReviewCase, PluginSubmission.current_review_case_id == PluginReviewCase.id)
            count_query = count_query.join(PluginReviewComment, PluginReviewComment.case_id == PluginReviewCase.id)
            if filters.severity is not None:
                conditions.append(PluginReviewComment.severity == filters.severity)
            if filters.unresolved_only:
                conditions.append(PluginReviewComment.is_resolved.is_(False))
            query = query.distinct()
            count_query = count_query.with_only_columns(func.count(func.distinct(PluginSubmission.id)))

        if conditions:
            query = query.where(and_(*conditions))
            count_query = count_query.where(and_(*conditions))

        if filters.scope == ReviewSubmissionScope.OPEN:
            result = await db.execute(
                query.options(
                    selectinload(PluginSubmission.current_snapshot),
                    selectinload(PluginSubmission.current_review_case),
                )
            )
            candidates = list(result.scalars().unique().all())
            current_case_ids = {
                submission.current_review_case_id
                for submission in candidates
                if submission.current_review_case_id is not None
            }
            unresolved_by_case: dict[int, int] = {}
            if current_case_ids:
                unresolved_result = await db.execute(
                    select(
                        PluginReviewComment.case_id,
                        func.count(PluginReviewComment.id),
                    )
                    .where(
                        PluginReviewComment.case_id.in_(current_case_ids),
                        PluginReviewComment.is_resolved.is_(False),
                    )
                    .group_by(PluginReviewComment.case_id)
                )
                unresolved_by_case = dict(unresolved_result.all())
            snapshots = [
                submission.current_snapshot
                for submission in candidates
                if submission.current_snapshot is not None
            ]
            matrices = await self.check_matrix_service.evaluate_many(
                db,
                snapshots=snapshots,
            )
            for submission in candidates:
                setattr(
                    submission,
                    "review_counts",
                    ReviewCounts(
                        unresolved=unresolved_by_case.get(
                            submission.current_review_case_id,
                            0,
                        )
                    ),
                )
                matrix = (
                    matrices.get(submission.current_snapshot_id)
                    if submission.current_snapshot_id is not None
                    else None
                )
                setattr(
                    submission,
                    "review_progress",
                    self._review_progress(submission, matrix),
                )
            facets = self._review_submission_facets()
            for submission in candidates:
                facets[self._review_responsibility(submission).value] += 1
            if filters.responsibility is not None:
                candidates = [
                    submission
                    for submission in candidates
                    if self._review_responsibility(submission)
                    == filters.responsibility
                ]
            priority = {
                ReviewResponsibility.REVIEWER: 0,
                ReviewResponsibility.AUTHOR: 1,
                ReviewResponsibility.SYSTEM: 2,
            }
            candidates.sort(
                key=lambda submission: (
                    priority[self._review_responsibility(submission)],
                    (
                        submission.submitted_at or submission.created_at
                    ).timestamp(),
                )
            )
            page_result = await self._review_submission_page(
                db,
                candidates,
                facets=facets,
                page=page,
                page_size=page_size,
            )
            for submission in page_result.items:
                matrix = (
                    matrices.get(submission.current_snapshot_id)
                    if submission.current_snapshot_id is not None
                    else None
                )
                self.enrich_submission_with_progress(submission, matrix)
            await self.attach_finding_threads(db, page_result.items)
            return page_result

        if filters.scope == ReviewSubmissionScope.ARCHIVE:
            result = await db.execute(query)
            candidates = list(result.scalars().unique().all())
            terminal_kinds = await self._terminal_kinds(db, candidates)
            facets = self._review_submission_facets()
            for submission in candidates:
                terminal_kind = terminal_kinds.get(
                    submission.id,
                    ReviewTerminalKind.UNKNOWN,
                )
                setattr(submission, "terminal_kind", terminal_kind)
                facets[terminal_kind.value] += 1
            if filters.terminal_kind is not None:
                candidates = [
                    submission
                    for submission in candidates
                    if terminal_kinds.get(
                        submission.id,
                        ReviewTerminalKind.UNKNOWN,
                    )
                    == filters.terminal_kind
                ]
            candidates.sort(
                key=lambda submission: submission.updated_at.timestamp(),
                reverse=True,
            )
            return await self._review_submission_page(
                db,
                candidates,
                facets=facets,
                page=page,
                page_size=page_size,
            )

        total = await db.scalar(count_query) or 0
        result = await db.execute(
            query.options(*self.load_options)
            .order_by(desc(PluginSubmission.updated_at))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        items = list(result.scalars().unique().all())
        total_pages = (total + page_size - 1) // page_size
        return SubmissionPage(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            has_next=page < total_pages,
            has_prev=page > 1,
            facets=self._review_submission_facets(),
        )

    @staticmethod
    def _review_responsibility(
        submission: PluginSubmission,
    ) -> ReviewResponsibility:
        progress = getattr(submission, "review_progress", None)
        if progress and progress.next_actor == ReviewProgressActor.AUTHOR:
            return ReviewResponsibility.AUTHOR
        if progress and progress.next_actor == ReviewProgressActor.SYSTEM:
            return ReviewResponsibility.SYSTEM
        return ReviewResponsibility.REVIEWER

    @staticmethod
    def _review_submission_facets() -> dict[str, int]:
        return {
            "reviewer": 0,
            "author": 0,
            "system": 0,
            "approved": 0,
            "rejected": 0,
            "author_withdrawn": 0,
            "reviewer_closed": 0,
            "superseded": 0,
            "unknown": 0,
        }

    async def _review_submission_page(
        self,
        db: AsyncSession,
        candidates: list[PluginSubmission],
        *,
        facets: dict[str, int],
        page: int,
        page_size: int,
    ) -> SubmissionPage:
        total = len(candidates)
        total_pages = (total + page_size - 1) // page_size
        offset = (page - 1) * page_size
        page_ids = [
            submission.id
            for submission in candidates[offset : offset + page_size]
        ]
        items = await self._load_submission_details(db, page_ids)
        return SubmissionPage(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            has_next=page < total_pages,
            has_prev=page > 1,
            facets=facets,
        )

    async def _load_submission_details(
        self,
        db: AsyncSession,
        submission_ids: list[int],
    ) -> list[PluginSubmission]:
        if not submission_ids:
            return []
        result = await db.execute(
            select(PluginSubmission)
            .options(*self.load_options)
            .where(PluginSubmission.id.in_(submission_ids))
            .execution_options(populate_existing=True)
        )
        submissions_by_id = {
            submission.id: submission
            for submission in result.scalars().unique().all()
        }
        return [
            submissions_by_id[submission_id]
            for submission_id in submission_ids
            if submission_id in submissions_by_id
        ]

    async def overview(self, db: AsyncSession) -> dict[str, int]:
        values = {key: 0 for key in ("draft", "submitted", "in_review", "closed", "approved", "rejected")}
        result = await db.execute(select(PluginSubmission.status, func.count()).group_by(PluginSubmission.status))
        for status, count in result.all():
            values[status.value] = count
        decision_result = await db.execute(select(PluginSubmission.decision, func.count()).group_by(PluginSubmission.decision))
        for decision, count in decision_result.all():
            if decision == ReviewDecision.APPROVED:
                values["approved"] = count
            elif decision == ReviewDecision.REJECTED:
                values["rejected"] = count
        values["unresolved_critical"] = await self._unresolved_count(db, ReviewCommentSeverity.CRITICAL)
        values["unresolved_major"] = await self._unresolved_count(db, ReviewCommentSeverity.MAJOR)
        return values

    async def get_submission(self, db: AsyncSession, submission_id: int) -> PluginSubmission | None:
        result = await db.execute(
            select(PluginSubmission)
            .options(
                *self.load_options,
                selectinload(PluginSubmission.review_cases).selectinload(PluginReviewCase.snapshot),
            )
            .where(PluginSubmission.id == submission_id)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def _reload_submission(self, db: AsyncSession, submission_id: int) -> PluginSubmission:
        submission = await self.get_submission(db, submission_id)
        if submission is None:
            raise RuntimeError(f"submission {submission_id} disappeared during transaction")
        return submission

    async def get_submission_with_events(self, db: AsyncSession, submission_id: int) -> tuple[PluginSubmission | None, list[PluginReviewEvent]]:
        submission = await self.get_submission(db, submission_id)
        if not submission:
            return None, []
        events = await db.execute(
            select(PluginReviewEvent)
            .where(PluginReviewEvent.submission_id == submission_id)
            .order_by(PluginReviewEvent.created_at)
        )
        return submission, list(events.scalars().all())

    async def get_case(self, db: AsyncSession, case_id: int) -> PluginReviewCase | None:
        result = await db.execute(
            select(PluginReviewCase)
            .options(selectinload(PluginReviewCase.comments), selectinload(PluginReviewCase.snapshot))
            .where(PluginReviewCase.id == case_id)
        )
        return result.scalar_one_or_none()

    async def get_comment(self, db: AsyncSession, comment_id: int) -> PluginReviewComment | None:
        return await db.get(PluginReviewComment, comment_id)

    @staticmethod
    def count_comments(comments: list[PluginReviewComment]) -> ReviewCounts:
        return summarize_review_comments(comments)

    def enrich_submission(self, submission: PluginSubmission) -> PluginSubmission:
        if submission.current_review_case:
            setattr(submission, "review_counts", self.count_comments(submission.current_review_case.comments or []))
        else:
            setattr(submission, "review_counts", ReviewCounts())
        setattr(
            submission,
            "author_name",
            (submission.author.display_name or submission.author.username)
            if submission.author
            else None,
        )
        return submission

    async def enrich_submissions_with_progress(
        self,
        db: AsyncSession,
        submissions: list[PluginSubmission],
    ) -> list[PluginSubmission]:
        snapshots = [
            submission.current_snapshot
            for submission in submissions
            if submission.current_snapshot is not None
        ]
        matrices = await self.check_matrix_service.evaluate_many(
            db,
            snapshots=snapshots,
        )
        terminal_kinds = await self._terminal_kinds(db, submissions)
        for submission in submissions:
            matrix = (
                matrices.get(submission.current_snapshot_id)
                if submission.current_snapshot_id is not None
                else None
            )
            self.enrich_submission_with_progress(submission, matrix)
            setattr(submission, "terminal_kind", terminal_kinds.get(submission.id))
        await self.attach_finding_threads(db, submissions)
        return submissions

    async def attach_finding_threads(
        self,
        db: AsyncSession,
        submissions: list[PluginSubmission],
    ) -> None:
        """Attach each loaded finding's conversation summary in one query.

        A submission can carry dozens of findings across its cases, so the
        summaries are fetched in a single batch and assembled in memory.
        Findings without a conversation keep ``thread=None``.
        """
        comments: dict[int, PluginReviewComment] = {}
        for submission in submissions:
            for comment in self._loaded_review_comments(submission):
                comments[comment.id] = comment
        if not comments:
            return
        summaries = await conversation_surface_service.finding_thread_summaries(
            db,
            comment_ids=comments.keys(),
        )
        for comment_id, comment in comments.items():
            setattr(comment, "thread", summaries.get(comment_id))

    async def attach_finding_thread(
        self,
        db: AsyncSession,
        comment: PluginReviewComment,
    ) -> PluginReviewComment:
        """Attach one finding's conversation summary (single-finding responses)."""
        summaries = await conversation_surface_service.finding_thread_summaries(
            db,
            comment_ids=(comment.id,),
        )
        setattr(comment, "thread", summaries.get(comment.id))
        return comment

    @classmethod
    def _loaded_review_comments(
        cls,
        submission: PluginSubmission,
    ) -> list[PluginReviewComment]:
        """Collect findings already loaded on this submission.

        Only loaded collections are read: touching an unloaded relationship would
        trigger a lazy load, which is exactly the N+1 this batch avoids (and it
        would fail outside a greenlet).
        """
        unloaded = sa_inspect(submission).unloaded
        cases: list[PluginReviewCase] = []
        if (
            "current_review_case" not in unloaded
            and submission.current_review_case is not None
        ):
            cases.append(submission.current_review_case)
        if "review_cases" not in unloaded:
            cases.extend(submission.review_cases)
        comments: dict[int, PluginReviewComment] = {}
        for review_case in cases:
            if "comments" in sa_inspect(review_case).unloaded:
                continue
            for comment in review_case.comments:
                comments[comment.id] = comment
        return list(comments.values())

    @staticmethod
    async def _terminal_kinds(
        db: AsyncSession,
        submissions: list[PluginSubmission],
    ) -> dict[int, ReviewTerminalKind]:
        terminal_kinds: dict[int, ReviewTerminalKind] = {}
        canceled_ids: list[int] = []
        for submission in submissions:
            if submission.status != SubmissionStatus.CLOSED:
                continue
            if submission.decision == ReviewDecision.APPROVED:
                terminal_kinds[submission.id] = ReviewTerminalKind.APPROVED
            elif submission.decision == ReviewDecision.REJECTED:
                terminal_kinds[submission.id] = ReviewTerminalKind.REJECTED
            elif submission.decision == ReviewDecision.SUPERSEDED:
                terminal_kinds[submission.id] = ReviewTerminalKind.SUPERSEDED
            elif submission.decision == ReviewDecision.CANCELED:
                canceled_ids.append(submission.id)
            else:
                terminal_kinds[submission.id] = ReviewTerminalKind.UNKNOWN
        if not canceled_ids:
            return terminal_kinds

        result = await db.execute(
            select(
                PluginReviewEvent.submission_id,
                PluginReviewEvent.event_type,
            )
            .where(
                PluginReviewEvent.submission_id.in_(canceled_ids),
                PluginReviewEvent.event_type.in_(
                    (ReviewEventType.WITHDRAWN, ReviewEventType.CLOSED)
                ),
            )
            .order_by(
                PluginReviewEvent.submission_id,
                PluginReviewEvent.created_at.desc(),
                PluginReviewEvent.id.desc(),
            )
        )
        for submission_id, event_type in result.all():
            if submission_id in terminal_kinds:
                continue
            terminal_kinds[submission_id] = (
                ReviewTerminalKind.AUTHOR_WITHDRAWN
                if event_type == ReviewEventType.WITHDRAWN
                else ReviewTerminalKind.REVIEWER_CLOSED
            )
        for submission_id in canceled_ids:
            terminal_kinds.setdefault(submission_id, ReviewTerminalKind.UNKNOWN)
        return terminal_kinds

    def enrich_submission_with_progress(
        self,
        submission: PluginSubmission,
        matrix: ReviewCheckMatrix | None,
    ) -> PluginSubmission:
        self.enrich_submission(submission)
        setattr(submission, "review_progress", self._review_progress(submission, matrix))
        return submission

    @staticmethod
    def _review_progress(
        submission: PluginSubmission,
        matrix: ReviewCheckMatrix | None,
    ) -> ReviewProgress:
        summary = SubmissionReviewService._automated_check_summary(matrix)
        if submission.status == SubmissionStatus.CLOSED:
            return ReviewProgress(
                phase="closed",
                next_actor="none",
                title=tr("review_progress.closed.title"),
                description=tr("review_progress.closed.description"),
                automated_check=summary,
            )
        if (
            submission.current_review_case is not None
            and submission.current_review_case.status == ReviewCaseStatus.OPEN
        ):
            counts = getattr(submission, "review_counts", ReviewCounts())
            if counts.unresolved > 0:
                return ReviewProgress(
                    phase="human_review",
                    next_actor="author",
                    title=tr("review_progress.author_action.title"),
                    description=tr("review_progress.author_action.description"),
                    automated_check=summary,
                )
            return ReviewProgress(
                phase="human_review",
                next_actor="reviewer",
                title=tr("review_progress.human_review.title"),
                description=tr("review_progress.human_review.description"),
                automated_check=summary,
            )
        checks = matrix.checks if matrix is not None else []
        if any(
            row.execution_state
            in {ReviewCheckExecutionState.QUEUED, ReviewCheckExecutionState.RUNNING}
            for row in checks
        ):
            return ReviewProgress(
                phase="checking",
                next_actor="system",
                title=tr("review_progress.checking.title"),
                description=tr("review_progress.checking.description"),
                automated_check=summary,
            )
        if any(is_degraded_plugin_verification(row) for row in checks):
            return ReviewProgress(
                phase="degraded_review",
                next_actor="reviewer",
                title=tr("review_progress.degraded.title"),
                description=tr("review_progress.degraded.description"),
                automated_check=summary,
            )
        error_check = next(
            (
                row
                for row in checks
                if row.required
                and row.conclusion
                in {ReviewCheckConclusion.ERROR, ReviewCheckConclusion.STALE}
            ),
            None,
        )
        if error_check is not None:
            if is_author_action_diagnostic(error_check.diagnostic_code):
                return ReviewProgress(
                    phase="author_action",
                    next_actor="author",
                    title=tr("review_progress.system_error.title"),
                    description=tr("review_progress.system_error.description"),
                    diagnostic_code=error_check.diagnostic_code,
                    automated_check=summary,
                )
            return ReviewProgress(
                phase="system_attention",
                next_actor="reviewer",
                title=tr("review_progress.system_error.title"),
                description=tr("review_progress.system_error.description"),
                diagnostic_code=error_check.diagnostic_code,
                automated_check=summary,
            )
        failed_check = next(
            (
                row
                for row in checks
                if row.required and row.conclusion == ReviewCheckConclusion.FAILED
            ),
            None,
        )
        if failed_check is not None:
            if failed_check.diagnostic_code in EVIDENCE_CONTRACT_DIAGNOSTICS:
                return ReviewProgress(
                    phase="system_attention",
                    next_actor="reviewer",
                    title=tr("review_progress.evidence_incomplete.title"),
                    description=tr("review_progress.evidence_incomplete.description"),
                    diagnostic_code=failed_check.diagnostic_code,
                    automated_check=summary,
                )
            return ReviewProgress(
                phase="author_action",
                next_actor="author",
                title=tr("review_progress.check_failed.title"),
                description=tr("review_progress.check_failed.description"),
                automated_check=summary,
            )
        if checks and all(
            not row.required
            or row.conclusion
            in {ReviewCheckConclusion.PASSED, ReviewCheckConclusion.WAIVED}
            for row in checks
        ):
            return ReviewProgress(
                phase="awaiting_human",
                next_actor="reviewer",
                title=tr("review_progress.awaiting_human.title"),
                description=tr("review_progress.awaiting_human.description"),
                automated_check=summary,
            )
        return ReviewProgress(
            phase="system_attention",
            next_actor="reviewer",
            title=tr("review_progress.not_started.title"),
            description=tr("review_progress.not_started.description"),
            automated_check=summary,
        )

    @staticmethod
    def _automated_check_summary(
        matrix: ReviewCheckMatrix | None,
    ) -> ReviewProgressAutomatedCheck | None:
        if matrix is None or not matrix.checks:
            return None
        rows = matrix.checks
        row = SubmissionReviewService._primary_check_row(rows)
        return ReviewProgressAutomatedCheck(
            execution_state=row.execution_state,
            conclusion=row.conclusion,
            finding_count=sum(candidate.finding_count for candidate in rows),
        )

    @staticmethod
    def _primary_check_row(rows: list[ReviewCheckRow]) -> ReviewCheckRow:
        priorities = (
            lambda row: row.execution_state
            in {ReviewCheckExecutionState.QUEUED, ReviewCheckExecutionState.RUNNING},
            lambda row: row.conclusion == ReviewCheckConclusion.ERROR,
            lambda row: row.conclusion == ReviewCheckConclusion.STALE,
            lambda row: row.conclusion == ReviewCheckConclusion.FAILED,
        )
        for predicate in priorities:
            match = next((row for row in rows if predicate(row)), None)
            if match is not None:
                return match
        return rows[0]

    async def _close_case(
        self,
        db: AsyncSession,
        *,
        review_case: PluginReviewCase,
        actor_id: int,
        decision: ReviewDecision,
        event_type: ReviewEventType,
        summary: str | None,
    ) -> PluginSubmission:
        if review_case.status != ReviewCaseStatus.OPEN:
            raise ConcurrentSubmissionTransitionError(
                tr('api.auto.submission_review_service.theStatusOfTheReviewCaseHasChanged2')
            )
        submission = await self.get_submission(db, review_case.submission_id)
        if submission is None:
            raise ValueError(tr('api.auto.submission_review_service.applicationDoesNotExist'))
        self._require_current_case_snapshot(submission, review_case)
        async with commit_or_rollback(db):
            closed_at = utc_now()
            await self._claim_open_case(
                db,
                review_case=review_case,
                decision=decision,
                actor_id=actor_id,
                summary=summary,
                closed_at=closed_at,
            )
            await self._claim_terminal_submission(
                db,
                submission=submission,
                review_case=review_case,
                decision=decision,
                closed_at=closed_at,
            )
            self._add_event(
                db,
                submission_id=submission.id,
                case_id=review_case.id,
                actor_id=actor_id,
                event_type=event_type,
                payload={"summary": summary},
            )
            await self.notification_service.concluded(
                db,
                submission=submission,
                actor_id=actor_id,
                case_id=review_case.id,
                decision=decision,
            )
        return await self._reload_submission(db, submission.id)

    @staticmethod
    def _require_current_case_snapshot(
        submission: PluginSubmission,
        review_case: PluginReviewCase,
    ) -> None:
        if (
            submission.status != SubmissionStatus.IN_REVIEW
            or submission.decision is not None
            or submission.closed_at is not None
            or submission.current_review_case_id != review_case.id
            or submission.current_snapshot_id != review_case.snapshot_id
        ):
            raise ConcurrentSubmissionTransitionError(
                tr('api.auto.submission_review_service.theApplicationStatusSnapshotOrReviewCaseHas')
            )

    async def _claim_open_case(
        self,
        db: AsyncSession,
        *,
        review_case: PluginReviewCase,
        decision: ReviewDecision | None = None,
        actor_id: int | None = None,
        summary: str | None = None,
        closed_at: datetime | None = None,
    ) -> None:
        """Acquire one mutation turn for an open case using its observed version."""
        expected_version = review_case.state_version
        values: dict = {"state_version": expected_version + 1}
        if decision is not None:
            values.update(
                status=ReviewCaseStatus.CLOSED,
                decision=decision,
                closed_by=actor_id,
                closed_at=closed_at or utc_now(),
                decision_summary=summary,
            )
        claim = await db.execute(
            update(PluginReviewCase)
            .where(
                PluginReviewCase.id == review_case.id,
                PluginReviewCase.submission_id == review_case.submission_id,
                PluginReviewCase.snapshot_id == review_case.snapshot_id,
                PluginReviewCase.status == ReviewCaseStatus.OPEN,
                PluginReviewCase.state_version == expected_version,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if claim.rowcount != 1:
            raise ConcurrentSubmissionTransitionError(
                tr('api.auto.submission_review_service.theStatusOfTheReviewCaseHasChanged2')
            )

    async def _claim_terminal_submission(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        review_case: PluginReviewCase,
        decision: ReviewDecision,
        closed_at: datetime,
    ) -> None:
        claim = await db.execute(
            update(PluginSubmission)
            .where(
                PluginSubmission.id == submission.id,
                PluginSubmission.status == SubmissionStatus.IN_REVIEW,
                PluginSubmission.current_snapshot_id == review_case.snapshot_id,
                PluginSubmission.current_review_case_id == review_case.id,
            )
            .values(
                status=SubmissionStatus.CLOSED,
                decision=decision,
                closed_at=closed_at,
                updated_at=closed_at,
            )
            .execution_options(synchronize_session=False)
        )
        if claim.rowcount != 1:
            raise ConcurrentSubmissionTransitionError(
                tr('api.auto.submission_review_service.theApplicationStatusHasChangedPleaseRefreshAnd')
            )

    async def _ensure_approved_plugin(self, db: AsyncSession, submission: PluginSubmission) -> Plugin:
        snapshot = submission.current_snapshot
        if snapshot is None:
            raise ValueError(tr('api.auto.submission_review_service.applicationIsMissingCurrentSnapshot5'))
        if submission.plugin_id:
            plugin = await db.get(Plugin, submission.plugin_id)
            if not plugin:
                raise ValueError(tr('api.auto.submission_review_service.theBindingPluginDoesNotExist'))
            plugin.status = PluginStatus.APPROVED
            plugin.published_at = plugin.published_at or utc_now()
            return plugin

        existing = await db.scalar(select(Plugin).where(Plugin.slug == snapshot.plugin_slug))
        if existing:
            raise ValueError(tr('api.auto.submission_review_service.plugInSlugValueAlreadyExists', value1=snapshot.plugin_slug))
        author = await db.get(User, submission.author_id)
        zone_id = None
        if snapshot.zone_slug:
            zone_id = await db.scalar(select(Zone.id).where(Zone.slug == snapshot.zone_slug))
        plugin = Plugin(
            name=snapshot.plugin_name,
            slug=snapshot.plugin_slug,
            description=snapshot.description,
            short_description=snapshot.short_description,
            icon_url=snapshot.icon_url,
            author_id=submission.author_id,
            author_name=author.username if author else "",
            repo_url=snapshot.repo_url,
            zone_id=zone_id,
            tags=snapshot.tags or [],
            status=PluginStatus.APPROVED,
            published_at=utc_now(),
        )
        db.add(plugin)
        await db.flush()
        return plugin

    @staticmethod
    def _revision_differs(
        base: PluginSubmissionSnapshot,
        merged: SubmissionDraftCreate,
    ) -> bool:
        return any(
            (
                base.repo_url != merged.repo_url,
                base.plugin_name != merged.plugin_name,
                base.plugin_slug != merged.plugin_slug,
                base.description != merged.description,
                base.short_description != merged.short_description,
                base.zone_slug != merged.zone_slug,
                list(base.tags or []) != list(merged.tags),
                base.submitted_ref != merged.submitted_ref,
                (base.resolved_commit or "").lower()
                != (merged.resolved_commit or "").lower(),
                base.license_name != merged.license_name,
                dict(base.snapshot_metadata or {}) != dict(merged.metadata),
            )
        )

    @staticmethod
    def _apply_verified_target(
        data: SubmissionDraftCreate,
        target: VerifiedRepositoryTarget,
    ) -> SubmissionDraftCreate:
        return data.model_copy(
            update={
                "submitted_ref": target.submitted_ref,
                "resolved_commit": target.commit_sha,
                "commit_url": target.commit_url,
            }
        )

    @staticmethod
    def _apply_target_to_snapshot(
        snapshot: PluginSubmissionSnapshot,
        target: VerifiedRepositoryTarget,
    ) -> None:
        snapshot.repo_owner = target.owner
        snapshot.repo_name = target.repository
        snapshot.submitted_ref = target.submitted_ref
        snapshot.resolved_commit = target.commit_sha
        snapshot.commit_url = target.commit_url

    @staticmethod
    def _build_snapshot(
        submission_id: int,
        revision_number: int,
        data: SubmissionDraftCreate,
    ) -> PluginSubmissionSnapshot:
        owner, repo = SubmissionReviewService._parse_github_repo(data.repo_url)
        return PluginSubmissionSnapshot(
            submission_id=submission_id,
            revision_number=revision_number,
            repo_url=data.repo_url,
            repo_owner=owner,
            repo_name=repo,
            submitted_ref=data.submitted_ref,
            resolved_commit=data.resolved_commit,
            commit_url=data.commit_url,
            actions_run_url=None,
            artifact_url=None,
            license_name=data.license_name,
            plugin_name=data.plugin_name,
            plugin_slug=data.plugin_slug,
            description=data.description,
            short_description=data.short_description,
            icon_url=data.icon_url,
            zone_slug=data.zone_slug,
            tags=data.tags,
            snapshot_metadata=data.metadata,
        )

    @staticmethod
    def _parse_github_repo(repo_url: str) -> tuple[str | None, str | None]:
        try:
            repository = parse_github_repository(repo_url)
        except ValueError:
            return None, None
        return repository.owner, repository.repository

    @staticmethod
    def _validate_icon_url(icon_url: str | None, repo_url: str) -> None:
        if icon_url:
            validate_github_repository_icon_url(icon_url, repo_url)

    @staticmethod
    def _validate_slug_matches_repo(repo_url: str, plugin_slug: str) -> None:
        _, repo = SubmissionReviewService._parse_github_repo(repo_url)
        if not repo:
            raise ValueError(tr('api.auto.submission_review_service.unableToResolvePluginRepositoryNameFromRepository'))
        expected = PluginValidator.extract_plugin_name(repo)
        if not expected:
            raise ValueError(tr('api.auto.submission_review_service.theRepositoryNameDoesNotMeetTheN'))
        if plugin_slug != expected:
            raise ValueError(
                tr('api.auto.submission_review_service.thePlugInSlugMustBeConsistentWith', value1=expected, value2=plugin_slug)
            )

    @staticmethod
    def _validate_repo(repo_url: str) -> None:
        valid, error = validate_plugin_repo(repo_url)
        if not valid:
            raise ValueError(tr('api.auto.submission_review_service.warehouseAddressVerificationFailedValue', value1=error))

    @staticmethod
    async def _ensure_repository_available(
        db: AsyncSession,
        *,
        author_id: int,
        repo_url: str,
        exclude_submission_id: int | None = None,
    ) -> None:
        repository_identity = parse_github_repository(repo_url)
        owner_key, repository_key = repository_identity.comparison_key
        query = (
            select(PluginSubmission.id)
            .join(
                PluginSubmissionSnapshot,
                PluginSubmission.current_snapshot_id == PluginSubmissionSnapshot.id,
            )
            .where(
                PluginSubmission.author_id == author_id,
                PluginSubmission.status != SubmissionStatus.CLOSED,
                func.lower(PluginSubmissionSnapshot.repo_owner) == owner_key,
                func.lower(PluginSubmissionSnapshot.repo_name) == repository_key,
            )
            .order_by(PluginSubmission.id)
            .limit(1)
        )
        if exclude_submission_id is not None:
            query = query.where(PluginSubmission.id != exclude_submission_id)
        existing_id = await db.scalar(query)
        if existing_id is not None:
            raise OpenSubmissionExistsError(existing_id)

    @asynccontextmanager
    async def _serialized_repository_write(self, db: AsyncSession):
        async with self._repository_identity_lock:
            async with commit_or_rollback(db):
                yield

    @staticmethod
    def _require_open_case(review_case: PluginReviewCase) -> None:
        if review_case.status != ReviewCaseStatus.OPEN:
            raise ConcurrentSubmissionTransitionError(
                tr('api.auto.submission_review_service.theStatusOfTheReviewCaseHasChanged3')
            )

    @staticmethod
    def _add_event(
        db: AsyncSession,
        *,
        submission_id: int,
        event_type: ReviewEventType,
        actor_id: int | None = None,
        case_id: int | None = None,
        payload: dict | None = None,
    ) -> PluginReviewEvent:
        event = PluginReviewEvent(
            submission_id=submission_id,
            case_id=case_id,
            actor_id=actor_id,
            event_type=event_type,
            payload=payload or {},
        )
        db.add(event)
        return event

    @staticmethod
    async def _unresolved_count(db: AsyncSession, severity: ReviewCommentSeverity) -> int:
        result = await db.execute(
            select(func.count(PluginReviewComment.id)).where(
                PluginReviewComment.severity == severity,
                PluginReviewComment.is_resolved.is_(False),
            )
        )
        return result.scalar() or 0
