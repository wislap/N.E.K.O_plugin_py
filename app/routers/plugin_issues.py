from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user_optional, require_verified_user
from app.i18n import tr
from app.models.conversation import PluginIssueState
from app.models.plugin import Plugin, PluginStatus
from app.models.user import User
from app.schemas.conversation import (
    ConversationMessageCreate,
    ConversationMessageList,
    ConversationMessageRead,
    MessageHideRequest,
)
from app.schemas.plugin_issue import (
    PluginIssueCreate,
    PluginIssueDetail,
    PluginIssueList,
)
from app.services.plugin_issue_service import (
    IssueClosedError,
    IssueHiddenError,
    IssuePermissionError,
    plugin_issue_service,
)
from app.services.conversation_service import (
    MessageIdempotencyConflictError,
    ReplyTargetError,
)
from app.services.plugin_service import PluginService


router = APIRouter(prefix="/plugins/{plugin_id}/issues", tags=["plugin-issues"])


async def _public_plugin(db: AsyncSession, plugin_id: int) -> Plugin:
    plugin = await PluginService.get_plugin_by_id(db, plugin_id)
    if plugin is None or plugin.status != PluginStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr("api.plugin_issues.plugin_not_found"),
        )
    return plugin


@router.post("", response_model=PluginIssueDetail, status_code=status.HTTP_201_CREATED)
async def create_plugin_issue(
    plugin_id: int,
    data: PluginIssueCreate,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    plugin = await _public_plugin(db, plugin_id)
    try:
        return await plugin_issue_service.create_issue(
            db,
            plugin=plugin,
            actor=actor,
            title=data.title,
            body=data.body,
            client_request_id=data.client_request_id,
        )
    except MessageIdempotencyConflictError as error:
        raise HTTPException(
            status_code=409,
            detail=tr("api.plugin_issues.idempotency_conflict"),
        ) from error


@router.get("", response_model=PluginIssueList)
async def list_plugin_issues(
    plugin_id: int,
    issue_state: PluginIssueState | None = Query(None, alias="state"),
    before_id: int | None = Query(None, ge=1),
    limit: int = Query(20, ge=1, le=100),
    actor: User | None = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_db),
):
    plugin = await _public_plugin(db, plugin_id)
    page = await plugin_issue_service.list_issues(
        db,
        plugin=plugin,
        actor=actor,
        state=issue_state,
        before_id=before_id,
        limit=limit,
    )
    return PluginIssueList(
        items=page.items,
        next_cursor=page.next_cursor,
        can_create=plugin_issue_service.can_create_issue(actor),
    )


@router.get("/{issue_id}", response_model=PluginIssueDetail)
async def get_plugin_issue(
    plugin_id: int,
    issue_id: int,
    actor: User | None = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_db),
):
    plugin = await _public_plugin(db, plugin_id)
    try:
        return await plugin_issue_service.get_issue_detail(
            db,
            plugin=plugin,
            issue_id=issue_id,
            actor=actor,
        )
    except LookupError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr("api.plugin_issues.issue_not_found"),
        ) from error


@router.post(
    "/{issue_id}/messages",
    response_model=ConversationMessageRead,
    status_code=status.HTTP_201_CREATED,
)
async def add_plugin_issue_message(
    plugin_id: int,
    issue_id: int,
    data: ConversationMessageCreate,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    plugin = await _public_plugin(db, plugin_id)
    try:
        return await plugin_issue_service.add_message(
            db,
            plugin=plugin,
            issue_id=issue_id,
            actor=actor,
            body=data.body,
            reply_to_id=data.reply_to_id,
            client_message_id=data.client_message_id,
        )
    except LookupError as error:
        raise HTTPException(
            status_code=404,
            detail=tr("api.plugin_issues.issue_not_found"),
        ) from error
    except ReplyTargetError as error:
        raise HTTPException(
            status_code=400,
            detail=tr("api.plugin_issues.invalid_reply_target"),
        ) from error
    except IssueClosedError as error:
        raise HTTPException(
            status_code=409,
            detail=tr("api.plugin_issues.issue_closed"),
        ) from error
    except IssueHiddenError as error:
        raise HTTPException(
            status_code=409,
            detail=tr("api.plugin_issues.issue_hidden"),
        ) from error
    except MessageIdempotencyConflictError as error:
        raise HTTPException(
            status_code=409,
            detail=tr("api.plugin_issues.idempotency_conflict"),
        ) from error


@router.get("/{issue_id}/messages", response_model=ConversationMessageList)
async def list_plugin_issue_messages(
    plugin_id: int,
    issue_id: int,
    after_id: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    actor: User | None = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_db),
):
    plugin = await _public_plugin(db, plugin_id)
    try:
        page = await plugin_issue_service.list_messages(
            db,
            plugin=plugin,
            issue_id=issue_id,
            actor=actor,
            after_id=after_id,
            limit=limit,
        )
    except LookupError as error:
        raise HTTPException(
            status_code=404,
            detail=tr("api.plugin_issues.issue_not_found"),
        ) from error
    return ConversationMessageList(items=page.items, next_cursor=page.next_cursor)


async def _transition_issue(
    *,
    db: AsyncSession,
    plugin_id: int,
    issue_id: int,
    actor: User,
    target_state: PluginIssueState,
) -> PluginIssueDetail:
    plugin = await _public_plugin(db, plugin_id)
    try:
        return await plugin_issue_service.transition_issue(
            db,
            plugin=plugin,
            issue_id=issue_id,
            actor=actor,
            target_state=target_state,
        )
    except LookupError as error:
        raise HTTPException(
            status_code=404,
            detail=tr("api.plugin_issues.issue_not_found"),
        ) from error
    except IssuePermissionError as error:
        raise HTTPException(
            status_code=403,
            detail=tr("api.plugin_issues.permission_denied"),
        ) from error


@router.post("/{issue_id}/close", response_model=PluginIssueDetail)
async def close_plugin_issue(
    plugin_id: int,
    issue_id: int,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    return await _transition_issue(
        db=db,
        plugin_id=plugin_id,
        issue_id=issue_id,
        actor=actor,
        target_state=PluginIssueState.CLOSED,
    )


@router.post("/{issue_id}/reopen", response_model=PluginIssueDetail)
async def reopen_plugin_issue(
    plugin_id: int,
    issue_id: int,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    return await _transition_issue(
        db=db,
        plugin_id=plugin_id,
        issue_id=issue_id,
        actor=actor,
        target_state=PluginIssueState.OPEN,
    )


async def _moderate_issue(
    *,
    db: AsyncSession,
    plugin_id: int,
    issue_id: int,
    actor: User,
    hidden: bool,
    reason: str | None = None,
) -> PluginIssueDetail:
    plugin = await _public_plugin(db, plugin_id)
    try:
        return await plugin_issue_service.moderate_issue(
            db,
            plugin=plugin,
            issue_id=issue_id,
            actor=actor,
            hidden=hidden,
            reason=reason,
        )
    except LookupError as error:
        raise HTTPException(
            status_code=404,
            detail=tr("api.plugin_issues.issue_not_found"),
        ) from error
    except IssuePermissionError as error:
        raise HTTPException(
            status_code=403,
            detail=tr("api.plugin_issues.moderation_forbidden"),
        ) from error


@router.post("/{issue_id}/hide", response_model=PluginIssueDetail)
async def hide_plugin_issue(
    plugin_id: int,
    issue_id: int,
    data: MessageHideRequest,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    return await _moderate_issue(
        db=db,
        plugin_id=plugin_id,
        issue_id=issue_id,
        actor=actor,
        hidden=True,
        reason=data.reason,
    )


@router.post("/{issue_id}/unhide", response_model=PluginIssueDetail)
async def unhide_plugin_issue(
    plugin_id: int,
    issue_id: int,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    return await _moderate_issue(
        db=db,
        plugin_id=plugin_id,
        issue_id=issue_id,
        actor=actor,
        hidden=False,
    )


async def _moderate_message(
    *,
    db: AsyncSession,
    plugin_id: int,
    issue_id: int,
    message_id: int,
    actor: User,
    hidden: bool,
    reason: str | None = None,
) -> ConversationMessageRead:
    plugin = await _public_plugin(db, plugin_id)
    try:
        return await plugin_issue_service.moderate_message(
            db,
            plugin=plugin,
            issue_id=issue_id,
            message_id=message_id,
            actor=actor,
            hidden=hidden,
            reason=reason,
        )
    except LookupError as error:
        raise HTTPException(
            status_code=404,
            detail=tr("api.plugin_issues.message_not_found"),
        ) from error
    except IssuePermissionError as error:
        raise HTTPException(
            status_code=403,
            detail=tr("api.plugin_issues.moderation_forbidden"),
        ) from error


@router.post(
    "/{issue_id}/messages/{message_id}/hide",
    response_model=ConversationMessageRead,
)
async def hide_plugin_issue_message(
    plugin_id: int,
    issue_id: int,
    message_id: int,
    data: MessageHideRequest,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    return await _moderate_message(
        db=db,
        plugin_id=plugin_id,
        issue_id=issue_id,
        message_id=message_id,
        actor=actor,
        hidden=True,
        reason=data.reason,
    )


@router.post(
    "/{issue_id}/messages/{message_id}/unhide",
    response_model=ConversationMessageRead,
)
async def unhide_plugin_issue_message(
    plugin_id: int,
    issue_id: int,
    message_id: int,
    actor: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    return await _moderate_message(
        db=db,
        plugin_id=plugin_id,
        issue_id=issue_id,
        message_id=message_id,
        actor=actor,
        hidden=False,
    )
