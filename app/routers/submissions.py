from app.i18n import tr
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user, require_verified_user
from app.models.plugin_submission import ReviewDecision, SubmissionStatus
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.plugin_submission import (
    PluginSubmission,
    PluginSubmissionDetail,
    RepositoryPreview,
    RepositoryPreviewRequest,
    SubmissionDraftCreate,
    SubmissionDraftUpdate,
    SubmissionRevisionCreate,
    SubmitRequest,
)
from app.schemas.review_finding_diff import ReviewFindingDiff
from app.schemas.review_timeline import ReviewTimelineItem
from app.schemas.submission_review_visibility import (
    AuthorReviewCheck,
    AuthorReviewCheckMatrix,
    AuthorReviewEvidenceCollection,
    AuthorReviewEvidenceRun,
)
from app.schemas.submission_workspace import SubmissionWorkspace
from app.services.review_check_matrix import review_check_matrix_service
from app.services.repository_preview_service import repository_preview_service
from app.services.review_evidence_service import review_evidence_service
from app.services.review_finding_diff_service import review_finding_diff_service
from app.services.review_job_service import review_job_service
from app.services.review_timeline_service import review_timeline_service
from app.services.submission_review_service import (
    ConcurrentSubmissionTransitionError,
    OpenSubmissionExistsError,
    StaleSubmissionRevisionError,
    SubmissionFilters,
    SubmissionPayloadTooLargeError,
    SubmissionReviewService,
)
from app.services.submission_workspace_service import submission_workspace_service

router = APIRouter(prefix="/review/submissions", tags=["review-submissions"])
service = SubmissionReviewService()


def _bad_request(error: ValueError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))


def _open_submission_conflict(error: OpenSubmissionExistsError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "open_submission_exists",
            "message": str(error),
            "submission_id": error.submission_id,
        },
    )


def _payload_too_large(error: SubmissionPayloadTooLargeError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={
            "code": "submission_content_too_large",
            "message": str(error),
            "max_chars": error.max_chars,
        },
    )


@router.post("/repository-preview", response_model=RepositoryPreview)
async def preview_submission_repository(
    data: RepositoryPreviewRequest,
    current_user: User = Depends(require_verified_user),
):
    del current_user
    try:
        return await repository_preview_service.preview(
            repo_url=data.repo_url,
            submitted_ref=data.submitted_ref,
        )
    except ValueError as error:
        raise _bad_request(error)


async def _require_owned_submission(
    db: AsyncSession,
    submission_id: int,
    current_user: User,
):
    submission = await service.get_submission(db, submission_id)
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.submissions.submitApplicationDoesNotExist3'))
    if submission.author_id != current_user.id and not current_user.has_permission("plugin:review"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=tr('api.auto.submissions.donTHavePermissionToAccessThisSubmission2'))
    return submission


@router.post("/drafts", response_model=PluginSubmission, status_code=status.HTTP_201_CREATED)
async def create_submission_draft(
    data: SubmissionDraftCreate,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        submission = await service.create_draft(db, author_id=current_user.id, data=data)
        return (await service.enrich_submissions_with_progress(db, [submission]))[0]
    except OpenSubmissionExistsError as error:
        raise _open_submission_conflict(error)
    except ValueError as error:
        raise _bad_request(error)


@router.get("/mine", response_model=PaginatedResponse[PluginSubmission])
async def list_my_submissions(
    q: str | None = Query(None),
    submission_status: SubmissionStatus | None = Query(None, alias="status"),
    decision: ReviewDecision | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await service.list_submissions(
        db,
        filters=SubmissionFilters(q=q, status=submission_status, decision=decision),
        page=page,
        page_size=page_size,
        author_id=current_user.id,
    )
    result.items = await service.enrich_submissions_with_progress(db, result.items)
    return result


@router.get("/{submission_id}", response_model=PluginSubmissionDetail)
async def get_submission_detail(
    submission_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    submission, events = await service.get_submission_with_events(db, submission_id)
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.submissions.submitApplicationDoesNotExist3'))
    if submission.author_id != current_user.id and not current_user.has_permission("plugin:review"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=tr('api.auto.submissions.donTHavePermissionToAccessThisSubmission2'))
    setattr(submission, "events", events)
    return (await service.enrich_submissions_with_progress(db, [submission]))[0]


@router.get("/{submission_id}/workspace", response_model=SubmissionWorkspace)
async def get_submission_workspace(
    submission_id: int,
    activity_cursor: str | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    submission = await _require_owned_submission(db, submission_id, current_user)
    matrix = (
        await review_check_matrix_service.evaluate(db, snapshot=submission.current_snapshot)
        if submission.current_snapshot is not None
        else None
    )
    enriched = service.enrich_submission_with_progress(submission, matrix)
    try:
        return await submission_workspace_service.build(
            db,
            submission=enriched,
            evaluated_matrix=matrix,
            activity_cursor=activity_cursor,
        )
    except ValueError as error:
        raise _bad_request(error)


@router.get("/{submission_id}/timeline", response_model=list[ReviewTimelineItem])
async def get_submission_timeline(
    submission_id: int,
    limit: int = Query(200, ge=1, le=200),
    cursor: str | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    submission = await _require_owned_submission(db, submission_id, current_user)
    try:
        return await review_timeline_service.list_for_submission(
            db,
            submission=submission,
            include_internal_details=False,
            limit=limit,
            cursor=cursor,
        )
    except ValueError as error:
        raise _bad_request(error)


@router.get(
    "/{submission_id}/snapshots/{snapshot_id}/check-matrix",
    response_model=AuthorReviewCheckMatrix,
)
async def get_owned_snapshot_review_check_matrix(
    submission_id: int,
    snapshot_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_submission(db, submission_id, current_user)
    snapshot = await review_evidence_service.get_submission_snapshot(
        db,
        submission_id=submission_id,
        snapshot_id=snapshot_id,
    )
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.review_approval_policy.contributionSnapshotDoesNotExist'))
    matrix = await review_check_matrix_service.evaluate(db, snapshot=snapshot)
    return AuthorReviewCheckMatrix(
        snapshot_id=matrix.snapshot_id,
        commit_sha=matrix.commit_sha,
        checks=[AuthorReviewCheck.model_validate(check) for check in matrix.checks],
    )


@router.post(
    "/{submission_id}/snapshots/{snapshot_id}/checks/{check_id}/jobs",
    response_model=AuthorReviewCheckMatrix,
    status_code=status.HTTP_202_ACCEPTED,
)
async def enqueue_owned_snapshot_review_check(
    submission_id: int,
    snapshot_id: int,
    check_id: str,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    submission = await _require_owned_submission(db, submission_id, current_user)
    if submission.author_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=tr('api.auto.submissions.onlyTheAuthorCanRecheck'))
    if submission.current_snapshot_id != snapshot_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=tr('api.auto.submissions.onlyTheCurrentContributionSnapshotCanBeRechecked'))
    if submission.status not in {SubmissionStatus.SUBMITTED, SubmissionStatus.IN_REVIEW}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=tr('api.auto.submissions.theCurrentSubmissionStatusCannotBeRechecked'))
    snapshot = await review_evidence_service.get_submission_snapshot(
        db,
        submission_id=submission_id,
        snapshot_id=snapshot_id,
    )
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.review_approval_policy.contributionSnapshotDoesNotExist'))
    try:
        await review_job_service.enqueue(
            db,
            snapshot=snapshot,
            requested_by=current_user.id,
            check_id=check_id,
        )
    except ValueError as error:
        raise _bad_request(error)
    matrix = await review_check_matrix_service.evaluate(db, snapshot=snapshot)
    return AuthorReviewCheckMatrix(
        snapshot_id=matrix.snapshot_id,
        commit_sha=matrix.commit_sha,
        checks=[AuthorReviewCheck.model_validate(check) for check in matrix.checks],
    )


@router.get(
    "/{submission_id}/snapshots/{snapshot_id}/evidence",
    response_model=AuthorReviewEvidenceCollection,
)
async def get_owned_snapshot_review_evidence(
    submission_id: int,
    snapshot_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_submission(db, submission_id, current_user)
    snapshot = await review_evidence_service.get_submission_snapshot(
        db,
        submission_id=submission_id,
        snapshot_id=snapshot_id,
    )
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.review_approval_policy.contributionSnapshotDoesNotExist'))
    source_snapshot_id, reuse_reason, runs = (
        await review_evidence_service.list_for_target(db, snapshot)
    )
    return AuthorReviewEvidenceCollection(
        snapshot_id=snapshot.id,
        source_snapshot_id=source_snapshot_id,
        reuse_reason=reuse_reason,
        commit_sha=snapshot.resolved_commit,
        runs=[AuthorReviewEvidenceRun.model_validate(run) for run in runs],
    )


@router.get(
    "/{submission_id}/snapshots/{snapshot_id}/finding-diff",
    response_model=ReviewFindingDiff,
)
async def get_owned_snapshot_review_finding_diff(
    submission_id: int,
    snapshot_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_owned_submission(db, submission_id, current_user)
    comparison = await review_finding_diff_service.compare(
        db,
        submission_id=submission_id,
        snapshot_id=snapshot_id,
    )
    if comparison is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.review_approval_policy.contributionSnapshotDoesNotExist'))
    return comparison


@router.put("/{submission_id}/draft", response_model=PluginSubmission)
async def update_submission_draft(
    submission_id: int,
    data: SubmissionDraftUpdate,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    submission = await _require_owned_submission(db, submission_id, current_user)
    try:
        updated = await service.update_draft(db, submission=submission, actor_id=current_user.id, data=data)
        return (await service.enrich_submissions_with_progress(db, [updated]))[0]
    except OpenSubmissionExistsError as error:
        raise _open_submission_conflict(error)
    except SubmissionPayloadTooLargeError as error:
        raise _payload_too_large(error)
    except ConcurrentSubmissionTransitionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)


@router.post("/{submission_id}/revision", response_model=PluginSubmissionDetail)
async def create_submission_revision(
    submission_id: int,
    data: SubmissionRevisionCreate,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    submission = await _require_owned_submission(db, submission_id, current_user)
    try:
        updated = await service.create_revision(
            db,
            submission=submission,
            actor_id=current_user.id,
            data=data,
        )
        detail, events = await service.get_submission_with_events(db, updated.id)
        if detail is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.submissions.submitApplicationDoesNotExist3'))
        setattr(detail, "events", events)
        return (await service.enrich_submissions_with_progress(db, [detail]))[0]
    except OpenSubmissionExistsError as error:
        raise _open_submission_conflict(error)
    except SubmissionPayloadTooLargeError as error:
        raise _payload_too_large(error)
    except StaleSubmissionRevisionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)


@router.post("/{submission_id}/submit", response_model=PluginSubmission)
async def submit_submission(
    submission_id: int,
    data: SubmitRequest | None = None,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    submission = await _require_owned_submission(db, submission_id, current_user)
    try:
        submitted = await service.submit(
            db,
            submission=submission,
            actor_id=current_user.id,
            note=data.note if data else None,
        )
        return (await service.enrich_submissions_with_progress(db, [submitted]))[0]
    except ConcurrentSubmissionTransitionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)


@router.post("/{submission_id}/withdraw", response_model=PluginSubmission)
async def withdraw_submission(
    submission_id: int,
    data: SubmitRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    submission = await _require_owned_submission(db, submission_id, current_user)
    try:
        withdrawn = await service.withdraw(
            db,
            submission=submission,
            actor_id=current_user.id,
            note=data.note if data else None,
        )
        return (await service.enrich_submissions_with_progress(db, [withdrawn]))[0]
    except ConcurrentSubmissionTransitionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)
