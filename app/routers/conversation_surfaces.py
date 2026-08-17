from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import (
    PermissionChecker,
    get_current_user_optional,
    require_verified_user,
)
from app.models.plugin import Plugin, PluginStatus
from app.models.plugin_submission import (
    PluginReviewCase,
    PluginReviewComment,
    PluginSubmission,
)
from app.models.user import User
from app.schemas.conversation import (
    ConversationMessageCreate,
    ConversationMessageRead,
    ConversationThreadRead,
    MessageHideRequest,
)
from app.services.conversation_service import (
    MessageIdempotencyConflictError,
    ReplyTargetError,
)
from app.services.conversation_surface_service import (
    SubmissionConversationReadOnlyError,
    conversation_surface_service,
)
from app.services.plugin_service import PluginService
from app.services.submission_review_service import SubmissionReviewService


router = APIRouter()
admin_router = APIRouter()
submission_service = SubmissionReviewService()
require_plugin_review = PermissionChecker("plugin:review")


async def _owned_submission(
    db: AsyncSession, submission_id: int, actor: User
) -> PluginSubmission:
    submission = await submission_service.get_submission(db, submission_id)
    if submission is None:
        raise HTTPException(status_code=404, detail="submission not found")
    if submission.author_id != actor.id:
        raise HTTPException(status_code=403, detail="submission conversation is private")
    return submission


async def _review_submission(
    db: AsyncSession, submission_id: int
) -> PluginSubmission:
    submission = await submission_service.get_submission(db, submission_id)
    if submission is None:
        raise HTTPException(status_code=404, detail="submission not found")
    return submission


async def _review_finding(db: AsyncSession, finding_id: int) -> PluginReviewComment:
    finding = await submission_service.get_comment(db, finding_id)
    if finding is None:
        raise HTTPException(status_code=404, detail="review finding not found")
    return finding


async def _submission_finding(
    db: AsyncSession, submission_id: int, finding_id: int
) -> PluginReviewComment:
    """Resolve a finding and assert it belongs to the given submission.

    The ownership check runs before any thread read, so a mismatched
    ``(submission_id, finding_id)`` pair can never return message content. The
    lookup is an explicit query rather than ``finding.case`` because lazy
    loading is not available on the async session.
    """
    finding = await _review_finding(db, finding_id)
    owning_submission_id = await db.scalar(
        select(PluginReviewCase.submission_id).where(
            PluginReviewCase.id == finding.case_id
        )
    )
    if owning_submission_id != submission_id:
        raise HTTPException(status_code=404, detail="review finding not found")
    return finding


async def _public_plugin(db: AsyncSession, plugin_id: int) -> Plugin:
    plugin = await PluginService.get_plugin_by_id(db, plugin_id)
    if plugin is None or plugin.status != PluginStatus.APPROVED:
        raise HTTPException(status_code=404, detail="plugin not found")
    return plugin


async def _add_submission_message(
    *,
    db: AsyncSession,
    submission: PluginSubmission,
    actor: User,
    is_reviewer: bool,
    data: ConversationMessageCreate,
) -> ConversationMessageRead:
    try:
        return await conversation_surface_service.add_submission_message(
            db,
            submission=submission,
            actor=actor,
            is_reviewer=is_reviewer,
            body=data.body,
            reply_to_id=data.reply_to_id,
            client_message_id=data.client_message_id,
        )
    except SubmissionConversationReadOnlyError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ReplyTargetError as error:
        raise HTTPException(status_code=400, detail="invalid reply target") from error
    except MessageIdempotencyConflictError as error:
        raise HTTPException(status_code=409, detail="idempotency conflict") from error


async def _add_finding_message(
    *,
    db: AsyncSession,
    finding: PluginReviewComment,
    actor: User,
    is_reviewer: bool,
    data: ConversationMessageCreate,
) -> ConversationMessageRead:
    try:
        return await conversation_surface_service.add_finding_message(
            db,
            finding=finding,
            actor=actor,
            is_reviewer=is_reviewer,
            body=data.body,
            reply_to_id=data.reply_to_id,
            client_message_id=data.client_message_id,
        )
    except SubmissionConversationReadOnlyError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ReplyTargetError as error:
        raise HTTPException(status_code=400, detail="invalid reply target") from error
    except MessageIdempotencyConflictError as error:
        raise HTTPException(status_code=409, detail="idempotency conflict") from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get(
    "/review/submissions/{submission_id}/conversation",
    response_model=ConversationThreadRead,
)
async def get_author_submission_conversation(
    submission_id: int,
    after_id: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    submission = await _owned_submission(db, submission_id, actor)
    return await conversation_surface_service.submission_thread(
        db,
        submission=submission,
        after_id=after_id,
        limit=limit,
    )


@router.post(
    "/review/submissions/{submission_id}/conversation/messages",
    response_model=ConversationMessageRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_author_submission_message(
    submission_id: int,
    data: ConversationMessageCreate,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    submission = await _owned_submission(db, submission_id, actor)
    return await _add_submission_message(
        db=db,
        submission=submission,
        actor=actor,
        is_reviewer=False,
        data=data,
    )


@admin_router.get(
    "/review/submissions/{submission_id}/conversation",
    response_model=ConversationThreadRead,
)
async def get_admin_submission_conversation(
    submission_id: int,
    after_id: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    actor: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    submission = await _review_submission(db, submission_id)
    return await conversation_surface_service.submission_thread(
        db,
        submission=submission,
        after_id=after_id,
        limit=limit,
    )


@admin_router.post(
    "/review/submissions/{submission_id}/conversation/messages",
    response_model=ConversationMessageRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_admin_submission_message(
    submission_id: int,
    data: ConversationMessageCreate,
    actor: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    submission = await _review_submission(db, submission_id)
    return await _add_submission_message(
        db=db,
        submission=submission,
        actor=actor,
        is_reviewer=True,
        data=data,
    )


@admin_router.get(
    "/review/findings/{finding_id}/conversation",
    response_model=ConversationThreadRead,
)
async def get_admin_finding_conversation(
    finding_id: int,
    after_id: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    actor: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    finding = await _review_finding(db, finding_id)
    return await conversation_surface_service.finding_thread(
        db,
        finding=finding,
        after_id=after_id,
        limit=limit,
    )


@admin_router.post(
    "/review/findings/{finding_id}/conversation/messages",
    response_model=ConversationMessageRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_admin_finding_message(
    finding_id: int,
    data: ConversationMessageCreate,
    actor: User = Depends(require_plugin_review),
    db: AsyncSession = Depends(get_db),
):
    finding = await _review_finding(db, finding_id)
    return await _add_finding_message(
        db=db,
        finding=finding,
        actor=actor,
        is_reviewer=True,
        data=data,
    )


@router.get(
    "/review/submissions/{submission_id}/findings/{finding_id}/conversation",
    response_model=ConversationThreadRead,
)
async def get_author_finding_conversation(
    submission_id: int,
    finding_id: int,
    after_id: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_submission(db, submission_id, actor)
    finding = await _submission_finding(db, submission_id, finding_id)
    return await conversation_surface_service.finding_thread(
        db,
        finding=finding,
        after_id=after_id,
        limit=limit,
    )


@router.post(
    "/review/submissions/{submission_id}/findings/{finding_id}/conversation/messages",
    response_model=ConversationMessageRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_author_finding_message(
    submission_id: int,
    finding_id: int,
    data: ConversationMessageCreate,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    await _owned_submission(db, submission_id, actor)
    finding = await _submission_finding(db, submission_id, finding_id)
    return await _add_finding_message(
        db=db,
        finding=finding,
        actor=actor,
        is_reviewer=False,
        data=data,
    )


@router.get(
    "/plugins/{plugin_id}/comments",
    response_model=ConversationThreadRead,
)
async def get_plugin_comments(
    plugin_id: int,
    after_id: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    actor: User | None = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_db),
):
    plugin = await _public_plugin(db, plugin_id)
    return await conversation_surface_service.plugin_comments(
        db,
        plugin=plugin,
        actor=actor,
        after_id=after_id,
        limit=limit,
    )


@router.post(
    "/plugins/{plugin_id}/comments/messages",
    response_model=ConversationMessageRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_plugin_comment(
    plugin_id: int,
    data: ConversationMessageCreate,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    plugin = await _public_plugin(db, plugin_id)
    try:
        return await conversation_surface_service.add_plugin_comment(
            db,
            plugin=plugin,
            actor=actor,
            body=data.body,
            reply_to_id=data.reply_to_id,
            client_message_id=data.client_message_id,
        )
    except ReplyTargetError as error:
        raise HTTPException(status_code=400, detail="invalid reply target") from error
    except MessageIdempotencyConflictError as error:
        raise HTTPException(status_code=409, detail="idempotency conflict") from error


async def _moderate_plugin_comment(
    *,
    db: AsyncSession,
    plugin_id: int,
    message_id: int,
    actor: User,
    hidden: bool,
    reason: str | None,
) -> ConversationMessageRead:
    plugin = await _public_plugin(db, plugin_id)
    try:
        return await conversation_surface_service.moderate_plugin_comment(
            db,
            plugin=plugin,
            actor=actor,
            message_id=message_id,
            hidden=hidden,
            reason=reason,
        )
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post(
    "/plugins/{plugin_id}/comments/messages/{message_id}/hide",
    response_model=ConversationMessageRead,
)
async def hide_plugin_comment(
    plugin_id: int,
    message_id: int,
    data: MessageHideRequest,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    return await _moderate_plugin_comment(
        db=db,
        plugin_id=plugin_id,
        message_id=message_id,
        actor=actor,
        hidden=True,
        reason=data.reason,
    )


@router.post(
    "/plugins/{plugin_id}/comments/messages/{message_id}/unhide",
    response_model=ConversationMessageRead,
)
async def unhide_plugin_comment(
    plugin_id: int,
    message_id: int,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    return await _moderate_plugin_comment(
        db=db,
        plugin_id=plugin_id,
        message_id=message_id,
        actor=actor,
        hidden=False,
        reason=None,
    )
