from app.i18n import tr
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import PermissionChecker
from app.models.plugin_submission import ReviewCommentSeverity, ReviewDecision, SubmissionStatus
from app.models.user import User
from app.schemas.plugin_submission import (
    PluginSubmission,
    PluginSubmissionDetail,
    ReviewComment,
    ReviewCommentCreate,
    ReviewCommentUpdate,
    ReviewDecisionRequest,
    ReviewOverview,
    ReviewResponsibility,
    ReviewStartRequest,
    ReviewSubmissionPage,
    ReviewTerminalKind,
)
from app.schemas.review_evidence import (
    ReviewEvidenceCollection,
    ReviewEvidenceWaiver,
    ReviewEvidenceWaiverCreate,
)
from app.schemas.review_finding_diff import ReviewFindingDiff
from app.schemas.review_approval import ReviewApprovalGate
from app.schemas.review_job import ReviewJob
from app.schemas.review_maintenance import ReviewMaintenanceStats
from app.schemas.review_operations import ReviewOperations
from app.schemas.review_check import ReviewCheckMatrix
from app.schemas.review_timeline import ReviewTimelineItem
from app.services.review_approval_policy import review_approval_policy
from app.services.review_evidence_service import review_evidence_service
from app.services.review_finding_diff_service import review_finding_diff_service
from app.services.review_evidence_waiver_service import review_evidence_waiver_service
from app.services.review_job_service import review_job_service
from app.services.review_maintenance_service import review_maintenance_service
from app.services.review_operations_service import review_operations_service
from app.services.review_check_matrix import review_check_matrix_service
from app.services.review_timeline_service import review_timeline_service
from app.services.submission_review_service import (
    ConcurrentSubmissionTransitionError,
    ReviewSubmissionScope,
    SubmissionFilters,
    SubmissionReviewService,
)

router = APIRouter(prefix="/review", tags=["admin-review"])
require_plugin_review = PermissionChecker("plugin:review")
service = SubmissionReviewService()


@router.get("/operations", response_model=ReviewOperations)
async def get_review_operations(
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    operations = await review_operations_service.snapshot(db)
    return ReviewOperations.model_validate(operations, from_attributes=True)


@router.get("/maintenance/stats", response_model=ReviewMaintenanceStats)
async def get_review_maintenance_stats(
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    stats = await review_maintenance_service.stats(db)
    return ReviewMaintenanceStats(
        **stats.__dict__,
        keep_runs_per_snapshot=review_maintenance_service.keep_runs_per_snapshot,
        job_retention_days=review_maintenance_service.job_retention_days,
        evidence_retention_days=review_maintenance_service.evidence_retention_days,
    )


def _bad_request(error: ValueError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(error))


async def _require_submission(db: AsyncSession, submission_id: int):
    submission = await service.get_submission(db, submission_id)
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.submissions.submitApplicationDoesNotExist3'))
    return submission


async def _require_case(db: AsyncSession, case_id: int):
    review_case = await service.get_case(db, case_id)
    if not review_case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.submission_review_service.theReviewCaseDoesNotExist2'))
    return review_case


async def _require_comment(db: AsyncSession, comment_id: int):
    comment = await service.get_comment(db, comment_id)
    if not comment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.review.moderationCommentDoesNotExist'))
    return comment


@router.get("/overview", response_model=ReviewOverview)
async def get_review_overview(
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    return await service.overview(db)


@router.get("/submissions", response_model=ReviewSubmissionPage)
async def list_review_submissions(
    q: str | None = Query(None),
    submission_status: SubmissionStatus | None = Query(None, alias="status"),
    decision: ReviewDecision | None = Query(None),
    severity: ReviewCommentSeverity | None = Query(None),
    unresolved_only: bool = Query(False),
    scope: ReviewSubmissionScope | None = Query(None),
    responsibility: ReviewResponsibility | None = Query(None),
    terminal_kind: ReviewTerminalKind | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    if responsibility is not None and scope != ReviewSubmissionScope.OPEN:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=tr('api.auto.review.responsibilityOnlyAppliesToOpenReviewQueues'),
        )
    if terminal_kind is not None and scope != ReviewSubmissionScope.ARCHIVE:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=tr('api.auto.review.terminalKindOnlyAppliesToAuditArchives'),
        )
    result = await service.list_submissions(
        db,
        filters=SubmissionFilters(
            q=q,
            status=submission_status,
            decision=decision,
            severity=severity,
            unresolved_only=unresolved_only,
            scope=scope,
            responsibility=responsibility,
            terminal_kind=terminal_kind,
        ),
        page=page,
        page_size=page_size,
    )
    if scope != ReviewSubmissionScope.OPEN:
        result.items = await service.enrich_submissions_with_progress(db, result.items)
    return result


@router.get("/submissions/{submission_id}", response_model=PluginSubmissionDetail)
async def get_admin_submission_detail(
    submission_id: int,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    submission, events = await service.get_submission_with_events(db, submission_id)
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.submissions.submitApplicationDoesNotExist3'))
    setattr(submission, "events", events)
    return (await service.enrich_submissions_with_progress(db, [submission]))[0]


@router.get(
    "/submissions/{submission_id}/timeline",
    response_model=list[ReviewTimelineItem],
)
async def get_admin_submission_timeline(
    submission_id: int,
    limit: int = Query(200, ge=1, le=200),
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    submission = await _require_submission(db, submission_id)
    return await review_timeline_service.list_for_submission(
        db,
        submission=submission,
        include_internal_details=True,
        limit=limit,
    )


@router.get(
    "/submissions/{submission_id}/approval-gate",
    response_model=ReviewApprovalGate,
)
async def get_submission_approval_gate(
    submission_id: int,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    submission = await _require_submission(db, submission_id)
    review_case = submission.current_review_case
    return await review_approval_policy.evaluate(
        db,
        submission=submission,
        review_case=review_case,
    )


@router.post(
    "/evidence/{evidence_run_id}/waiver",
    response_model=ReviewEvidenceWaiver,
    status_code=status.HTTP_201_CREATED,
)
async def create_evidence_waiver(
    evidence_run_id: int,
    data: ReviewEvidenceWaiverCreate,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await review_evidence_waiver_service.create(
            db,
            evidence_run_id=evidence_run_id,
            actor_id=current_user.id,
            reason=data.reason,
        )
    except ValueError as error:
        raise _bad_request(error)


@router.delete(
    "/evidence/{evidence_run_id}/waiver",
    response_model=ReviewEvidenceWaiver,
)
async def revoke_evidence_waiver(
    evidence_run_id: int,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await review_evidence_waiver_service.revoke(
            db,
            evidence_run_id=evidence_run_id,
            actor_id=current_user.id,
        )
    except ValueError as error:
        raise _bad_request(error)


@router.get(
    "/submissions/{submission_id}/snapshots/{snapshot_id}/evidence",
    response_model=ReviewEvidenceCollection,
)
async def get_snapshot_review_evidence(
    submission_id: int,
    snapshot_id: int,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    snapshot = await review_evidence_service.get_submission_snapshot(
        db,
        submission_id=submission_id,
        snapshot_id=snapshot_id,
    )
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.review_approval_policy.contributionSnapshotDoesNotExist'))
    runs = await review_evidence_service.list_for_snapshot(db, snapshot.id)
    return ReviewEvidenceCollection(
        snapshot_id=snapshot.id,
        commit_sha=snapshot.resolved_commit,
        runs=runs,
    )


@router.get(
    "/submissions/{submission_id}/snapshots/{snapshot_id}/finding-diff",
    response_model=ReviewFindingDiff,
)
async def get_snapshot_review_finding_diff(
    submission_id: int,
    snapshot_id: int,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    comparison = await review_finding_diff_service.compare(
        db,
        submission_id=submission_id,
        snapshot_id=snapshot_id,
    )
    if comparison is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.review_approval_policy.contributionSnapshotDoesNotExist'))
    return comparison


@router.post(
    "/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
    response_model=ReviewJob,
    status_code=status.HTTP_202_ACCEPTED,
)
async def enqueue_snapshot_review_job(
    submission_id: int,
    snapshot_id: int,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    snapshot = await review_evidence_service.get_submission_snapshot(
        db,
        submission_id=submission_id,
        snapshot_id=snapshot_id,
    )
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.review_approval_policy.contributionSnapshotDoesNotExist'))
    try:
        return await review_job_service.enqueue(
            db,
            snapshot=snapshot,
            requested_by=current_user.id,
        )
    except ValueError as error:
        raise _bad_request(error)


@router.get(
    "/submissions/{submission_id}/snapshots/{snapshot_id}/check-matrix",
    response_model=ReviewCheckMatrix,
)
async def get_snapshot_review_check_matrix(
    submission_id: int,
    snapshot_id: int,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    snapshot = await review_evidence_service.get_submission_snapshot(
        db,
        submission_id=submission_id,
        snapshot_id=snapshot_id,
    )
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.review_approval_policy.contributionSnapshotDoesNotExist'))
    return await review_check_matrix_service.evaluate(db, snapshot=snapshot)


@router.post(
    "/submissions/{submission_id}/snapshots/{snapshot_id}/checks/{check_id}/jobs",
    response_model=ReviewJob,
    status_code=status.HTTP_202_ACCEPTED,
)
async def enqueue_snapshot_check_job(
    submission_id: int,
    snapshot_id: int,
    check_id: str,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    snapshot = await review_evidence_service.get_submission_snapshot(
        db,
        submission_id=submission_id,
        snapshot_id=snapshot_id,
    )
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.review_approval_policy.contributionSnapshotDoesNotExist'))
    try:
        return await review_job_service.enqueue(
            db,
            snapshot=snapshot,
            requested_by=current_user.id,
            check_id=check_id,
        )
    except ValueError as error:
        raise _bad_request(error)


@router.get(
    "/submissions/{submission_id}/snapshots/{snapshot_id}/jobs",
    response_model=list[ReviewJob],
)
async def list_snapshot_review_jobs(
    submission_id: int,
    snapshot_id: int,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    snapshot = await review_evidence_service.get_submission_snapshot(
        db,
        submission_id=submission_id,
        snapshot_id=snapshot_id,
    )
    if snapshot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.review_approval_policy.contributionSnapshotDoesNotExist'))
    return await review_job_service.list_for_snapshot(db, snapshot.id)


@router.post("/submissions/{submission_id}/start", response_model=PluginSubmission)
async def start_submission_review(
    submission_id: int,
    data: ReviewStartRequest | None = None,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    submission = await _require_submission(db, submission_id)
    try:
        started = await service.start_review(
            db,
            submission=submission,
            reviewer_id=current_user.id,
            note=data.note if data else None,
        )
        return (await service.enrich_submissions_with_progress(db, [started]))[0]
    except ConcurrentSubmissionTransitionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)


@router.post("/cases/{case_id}/comments", response_model=ReviewComment, status_code=status.HTTP_201_CREATED)
async def add_review_comment(
    case_id: int,
    data: ReviewCommentCreate,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    review_case = await _require_case(db, case_id)
    try:
        created = await service.add_comment(
            db,
            review_case=review_case,
            actor_id=current_user.id,
            data=data,
        )
        # Single-finding responses carry the same `thread` shape as list paths.
        return await service.attach_finding_thread(db, created)
    except ConcurrentSubmissionTransitionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)


@router.patch("/comments/{comment_id}", response_model=ReviewComment)
async def update_review_comment(
    comment_id: int,
    data: ReviewCommentUpdate,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    comment = await _require_comment(db, comment_id)
    try:
        updated = await service.update_comment(
            db,
            comment=comment,
            actor_id=current_user.id,
            data=data,
        )
        return await service.attach_finding_thread(db, updated)
    except ConcurrentSubmissionTransitionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)


@router.post("/comments/{comment_id}/resolve", response_model=ReviewComment)
async def resolve_review_comment(
    comment_id: int,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    comment = await _require_comment(db, comment_id)
    try:
        resolved = await service.set_comment_resolved(
            db,
            comment=comment,
            actor_id=current_user.id,
            resolved=True,
        )
        return await service.attach_finding_thread(db, resolved)
    except ConcurrentSubmissionTransitionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)


@router.post("/comments/{comment_id}/reopen", response_model=ReviewComment)
async def reopen_review_comment(
    comment_id: int,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    comment = await _require_comment(db, comment_id)
    try:
        reopened = await service.set_comment_resolved(
            db,
            comment=comment,
            actor_id=current_user.id,
            resolved=False,
        )
        return await service.attach_finding_thread(db, reopened)
    except ConcurrentSubmissionTransitionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)


@router.post("/cases/{case_id}/approve", response_model=PluginSubmission)
async def approve_review_case(
    case_id: int,
    data: ReviewDecisionRequest | None = None,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    review_case = await _require_case(db, case_id)
    try:
        approved = await service.approve_case(
            db,
            review_case=review_case,
            actor_id=current_user.id,
            summary=data.summary if data else None,
            force=data.force if data else False,
        )
        return (await service.enrich_submissions_with_progress(db, [approved]))[0]
    except ConcurrentSubmissionTransitionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)


@router.post("/cases/{case_id}/reject", response_model=PluginSubmission)
async def reject_review_case(
    case_id: int,
    data: ReviewDecisionRequest | None = None,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    review_case = await _require_case(db, case_id)
    try:
        rejected = await service.reject_case(
            db,
            review_case=review_case,
            actor_id=current_user.id,
            summary=data.summary if data else None,
        )
        return (await service.enrich_submissions_with_progress(db, [rejected]))[0]
    except ConcurrentSubmissionTransitionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)


@router.post("/cases/{case_id}/close", response_model=PluginSubmission)
async def close_review_case(
    case_id: int,
    data: ReviewDecisionRequest | None = None,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    review_case = await _require_case(db, case_id)
    try:
        closed = await service.close_case(
            db,
            review_case=review_case,
            actor_id=current_user.id,
            summary=data.summary if data else None,
        )
        return (await service.enrich_submissions_with_progress(db, [closed]))[0]
    except ConcurrentSubmissionTransitionError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error))
    except ValueError as error:
        raise _bad_request(error)


@router.post("/submissions/{submission_id}/reopen", response_model=PluginSubmission)
async def reopen_review_case(
    submission_id: int,
    data: ReviewStartRequest | None = None,
    current_user: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    submission = await _require_submission(db, submission_id)
    try:
        reopened = await service.reopen_case(
            db,
            submission=submission,
            actor_id=current_user.id,
            note=data.note if data else None,
        )
        return (await service.enrich_submissions_with_progress(db, [reopened]))[0]
    except ValueError as error:
        raise _bad_request(error)
