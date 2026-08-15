from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.time import utc_now
from app.core.config import settings
from app.core.database_dialects import conflict_insert
from app.models.conversation import (
    Conversation,
    ConversationKind,
    ConversationMessage,
    ModerationAction,
    PluginIssue,
    PluginIssueModerationEvent,
    PluginIssueState,
)
from app.models.plugin import Plugin
from app.models.user import User
from app.schemas.conversation import ConversationActor, ConversationMessageRead
from app.schemas.plugin_issue import (
    PluginIssueCapabilities,
    PluginIssueDetail,
    PluginIssueSummary,
)
from app.services.conversation_service import (
    MessageIdempotencyConflictError,
    MessagePage,
    ReplyTargetError,
    conversation_service,
)
from app.services.notification_service import NotificationService


@dataclass(frozen=True)
class IssuePage:
    items: list[PluginIssueSummary]
    next_cursor: int | None


class IssueClosedError(RuntimeError):
    pass


class IssueHiddenError(RuntimeError):
    pass


class IssuePermissionError(RuntimeError):
    pass


class PluginIssueService:
    @staticmethod
    async def _serialize_sqlite_write(db: AsyncSession) -> None:
        """Acquire SQLite's one writer slot before reading mutable state."""
        if db.get_bind().dialect.name != "sqlite":
            return
        if db.in_transaction():
            await db.commit()
        await db.execute(text("BEGIN IMMEDIATE"))

    async def create_issue(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        actor: User,
        title: str,
        body: str,
        client_request_id: UUID,
    ) -> PluginIssueDetail:
        await self._serialize_sqlite_write(db)
        request_id = str(client_request_id)
        existing = (
            await db.execute(
                select(PluginIssue).where(
                    PluginIssue.author_id == actor.id,
                    PluginIssue.client_request_id == request_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            await self._validate_issue_replay(
                db,
                issue=existing,
                plugin=plugin,
                title=title,
                body=body,
            )
            await db.commit()
            return await self.get_issue_detail(
                db,
                plugin=plugin,
                issue_id=existing.id,
                actor=actor,
            )

        conversation = await conversation_service.create_with_initial_message(
            db,
            kind=ConversationKind.PLUGIN_ISSUE,
            actor_id=actor.id,
            body=body,
        )
        now = conversation.created_at
        inserted_issue_id = await db.scalar(
            conflict_insert(db, PluginIssue)
            .values(
                plugin_id=plugin.id,
                conversation_id=conversation.id,
                author_id=actor.id,
                client_request_id=request_id,
                title=title,
                state=PluginIssueState.OPEN,
                is_hidden=False,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(
                index_elements=["author_id", "client_request_id"]
            )
            .returning(PluginIssue.id)
        )
        if inserted_issue_id is None:
            await db.execute(
                delete(Conversation).where(Conversation.id == conversation.id)
            )
            existing = (
                await db.execute(
                    select(PluginIssue).where(
                        PluginIssue.author_id == actor.id,
                        PluginIssue.client_request_id == request_id,
                    )
                )
            ).scalar_one()
            await self._validate_issue_replay(
                db,
                issue=existing,
                plugin=plugin,
                title=title,
                body=body,
            )
            await db.commit()
            return await self.get_issue_detail(
                db,
                plugin=plugin,
                issue_id=existing.id,
                actor=actor,
            )

        if plugin.author_id != actor.id:
            await NotificationService.add_once(
                db,
                user_id=plugin.author_id,
                type="plugin_issue.created",
                title_key="notifications.plugin_issue_created.title",
                content_key="notifications.plugin_issue_created.content",
                content_params={
                    "author": actor.display_name or actor.username,
                    "plugin": plugin.name,
                    "issue": title,
                },
                target_url=(
                    f"/plugin/{plugin.id}?tab=issues&issue={inserted_issue_id}"
                ),
                dedupe_key=(
                    f"plugin-issue:{inserted_issue_id}:created:user:{plugin.author_id}"
                ),
            )
        await db.commit()
        return await self.get_issue_detail(
            db,
            plugin=plugin,
            issue_id=inserted_issue_id,
            actor=actor,
        )

    async def _validate_issue_replay(
        self,
        db: AsyncSession,
        *,
        issue: PluginIssue,
        plugin: Plugin,
        title: str,
        body: str,
    ) -> None:
        first_body = await db.scalar(
            select(ConversationMessage.body)
            .where(ConversationMessage.conversation_id == issue.conversation_id)
            .order_by(ConversationMessage.id.asc())
            .limit(1)
        )
        if issue.plugin_id != plugin.id or issue.title != title or first_body != body:
            raise MessageIdempotencyConflictError(
                "client_request_id has already been used for another issue"
            )

    async def add_message(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        issue_id: int,
        actor: User,
        body: str,
        reply_to_id: int | None,
        client_message_id: UUID,
    ) -> ConversationMessageRead:
        await self._serialize_sqlite_write(db)
        issue = (
            await db.execute(
                select(PluginIssue)
                .where(
                    PluginIssue.id == issue_id,
                    PluginIssue.plugin_id == plugin.id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if issue is None:
            raise LookupError("plugin issue not found")

        replay = await conversation_service.find_replay(
            db,
            conversation_id=issue.conversation_id,
            actor_id=actor.id,
            body=body,
            reply_to_id=reply_to_id,
            client_message_id=client_message_id,
        )
        if replay is not None:
            await db.commit()
            return await self.get_message(
                db,
                message_id=replay.message_id,
                actor=actor,
                issue=issue,
            )

        if issue.state != PluginIssueState.OPEN:
            raise IssueClosedError("closed issue does not accept new messages")
        if issue.is_hidden:
            raise IssueHiddenError("hidden issue does not accept new messages")

        append_result = await conversation_service.append_message(
            db,
            conversation_id=issue.conversation_id,
            actor_id=actor.id,
            body=body,
            reply_to_id=reply_to_id,
            client_message_id=client_message_id,
        )
        if not append_result.inserted:
            await db.commit()
            return await self.get_message(
                db,
                message_id=append_result.message_id,
                actor=actor,
                issue=issue,
            )

        issue.updated_at = utc_now()
        recipients = {issue.author_id, plugin.author_id}
        if append_result.reply_author_id is not None:
            recipients.add(append_result.reply_author_id)
        recipients.discard(actor.id)
        for recipient_id in recipients:
            await NotificationService.add_once(
                db,
                user_id=recipient_id,
                type="plugin_issue.message",
                title_key="notifications.plugin_issue_message.title",
                content_key="notifications.plugin_issue_message.content",
                content_params={
                    "author": actor.display_name or actor.username,
                    "issue": issue.title,
                },
                target_url=f"/plugin/{plugin.id}?tab=issues&issue={issue.id}",
                dedupe_key=(
                    f"plugin-issue:{issue.id}:message:{append_result.message_id}:"
                    f"user:{recipient_id}"
                ),
            )
        await db.commit()
        return await self.get_message(
            db,
            message_id=append_result.message_id,
            actor=actor,
            issue=issue,
        )

    async def get_message(
        self,
        db: AsyncSession,
        *,
        message_id: int,
        actor: User | None,
        issue: PluginIssue | None = None,
    ) -> ConversationMessageRead:
        can_moderate = self._can_moderate(actor)
        return await conversation_service.get_message(
            db,
            message_id=message_id,
            can_moderate=can_moderate,
            force_hidden=(issue is not None and issue.is_hidden and not can_moderate),
        )

    async def transition_issue(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        issue_id: int,
        actor: User,
        target_state: PluginIssueState,
    ) -> PluginIssueDetail:
        await self._serialize_sqlite_write(db)
        issue = (
            await db.execute(
                select(PluginIssue)
                .where(
                    PluginIssue.id == issue_id,
                    PluginIssue.plugin_id == plugin.id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if issue is None:
            raise LookupError("plugin issue not found")
        if not self._can_manage_issue(issue, plugin=plugin, actor=actor):
            raise IssuePermissionError("actor cannot change this issue")
        if issue.state != target_state:
            now = utc_now()
            issue.state = target_state
            issue.updated_at = now
            if target_state == PluginIssueState.CLOSED:
                issue.closed_at = now
                issue.closed_by_id = actor.id
            else:
                issue.closed_at = None
                issue.closed_by_id = None
            await db.commit()
        else:
            await db.commit()
        return await self.get_issue_detail(
            db,
            plugin=plugin,
            issue_id=issue_id,
            actor=actor,
        )

    async def moderate_message(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        issue_id: int,
        message_id: int,
        actor: User,
        hidden: bool,
        reason: str | None = None,
    ) -> ConversationMessageRead:
        if not self._can_moderate(actor):
            raise IssuePermissionError("actor cannot moderate conversation messages")
        await self._serialize_sqlite_write(db)
        issue = await db.scalar(
            select(PluginIssue).where(
                PluginIssue.id == issue_id,
                PluginIssue.plugin_id == plugin.id,
            )
        )
        if issue is None:
            raise LookupError("plugin issue not found")
        moderated_message_id = await conversation_service.moderate_message(
            db,
            conversation_id=issue.conversation_id,
            message_id=message_id,
            actor_id=actor.id,
            hidden=hidden,
            reason=reason,
        )
        await db.commit()
        return await self.get_message(
            db,
            message_id=moderated_message_id,
            actor=actor,
            issue=issue,
        )

    async def moderate_issue(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        issue_id: int,
        actor: User,
        hidden: bool,
        reason: str | None = None,
    ) -> PluginIssueDetail:
        if not self._can_moderate(actor):
            raise IssuePermissionError("actor cannot moderate plugin issues")
        await self._serialize_sqlite_write(db)
        issue = (
            await db.execute(
                select(PluginIssue)
                .where(
                    PluginIssue.id == issue_id,
                    PluginIssue.plugin_id == plugin.id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if issue is None:
            raise LookupError("plugin issue not found")
        if issue.is_hidden != hidden:
            now = utc_now()
            issue.is_hidden = hidden
            issue.hidden_at = now if hidden else None
            issue.hidden_by_id = actor.id if hidden else None
            issue.updated_at = now
            db.add(
                PluginIssueModerationEvent(
                    issue_id=issue.id,
                    actor_id=actor.id,
                    action=(ModerationAction.HIDE if hidden else ModerationAction.UNHIDE),
                    reason=reason,
                    created_at=now,
                )
            )
            if hidden:
                await NotificationService.redact_plugin_issue(
                    db,
                    target_url=f"/plugin/{plugin.id}?tab=issues&issue={issue.id}",
                )
        await db.commit()
        return await self.get_issue_detail(
            db,
            plugin=plugin,
            issue_id=issue_id,
            actor=actor,
        )

    async def list_issues(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        actor: User | None,
        state: PluginIssueState | None,
        before_id: int | None,
        limit: int,
    ) -> IssuePage:
        query = (
            select(PluginIssue)
            .options(
                selectinload(PluginIssue.author),
                selectinload(PluginIssue.conversation),
            )
            .where(PluginIssue.plugin_id == plugin.id)
            .order_by(PluginIssue.id.desc())
            .limit(limit + 1)
        )
        if state is not None:
            query = query.where(PluginIssue.state == state)
        if before_id is not None:
            query = query.where(PluginIssue.id < before_id)
        rows = list((await db.execute(query)).scalars().unique())
        has_next = len(rows) > limit
        visible_rows = rows[:limit]
        return IssuePage(
            items=[self._summary(row, plugin=plugin, actor=actor) for row in visible_rows],
            next_cursor=visible_rows[-1].id if has_next and visible_rows else None,
        )

    async def get_issue_detail(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        issue_id: int,
        actor: User | None,
        message_limit: int = 100,
    ) -> PluginIssueDetail:
        issue = (
            await db.execute(
                select(PluginIssue)
                .options(
                    selectinload(PluginIssue.author),
                    selectinload(PluginIssue.conversation),
                )
                .where(
                    PluginIssue.id == issue_id,
                    PluginIssue.plugin_id == plugin.id,
                )
            )
        ).scalar_one_or_none()
        if issue is None:
            raise LookupError("plugin issue not found")
        can_moderate = self._can_moderate(actor)
        message_page = await conversation_service.list_messages(
            db,
            conversation_id=issue.conversation_id,
            can_moderate=can_moderate,
            force_hidden=issue.is_hidden and not can_moderate,
            after_id=None,
            limit=message_limit,
        )
        summary = self._summary(issue, plugin=plugin, actor=actor)
        return PluginIssueDetail(
            **summary.model_dump(),
            messages=message_page.items,
            next_message_cursor=message_page.next_cursor,
        )

    async def list_messages(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        issue_id: int,
        actor: User | None,
        after_id: int | None,
        limit: int,
    ) -> MessagePage:
        issue = await db.scalar(
            select(PluginIssue).where(
                PluginIssue.id == issue_id,
                PluginIssue.plugin_id == plugin.id,
            )
        )
        if issue is None:
            raise LookupError("plugin issue not found")
        can_moderate = self._can_moderate(actor)
        return await conversation_service.list_messages(
            db,
            conversation_id=issue.conversation_id,
            can_moderate=can_moderate,
            force_hidden=issue.is_hidden and not can_moderate,
            after_id=after_id,
            limit=limit,
        )

    @staticmethod
    def _actor(user: User) -> ConversationActor:
        return ConversationActor.model_validate(user)

    def _summary(
        self,
        issue: PluginIssue,
        *,
        plugin: Plugin,
        actor: User | None,
    ) -> PluginIssueSummary:
        can_moderate = self._can_moderate(actor)
        can_manage = self._can_manage_issue(issue, plugin=plugin, actor=actor)
        is_open = issue.state == PluginIssueState.OPEN
        can_write = self._can_write(actor)
        return PluginIssueSummary(
            id=issue.id,
            plugin_id=issue.plugin_id,
            title=issue.title if can_moderate or not issue.is_hidden else None,
            state=issue.state,
            is_hidden=issue.is_hidden,
            author=self._actor(issue.author),
            message_count=issue.conversation.message_count,
            last_message_at=issue.conversation.last_message_at,
            created_at=issue.created_at,
            updated_at=issue.updated_at,
            capabilities=PluginIssueCapabilities(
                can_reply=can_write and is_open and not issue.is_hidden,
                can_close=can_manage and is_open,
                can_reopen=can_manage and not is_open,
                can_moderate=can_moderate,
                can_hide=can_moderate and not issue.is_hidden,
                can_unhide=can_moderate and issue.is_hidden,
            ),
        )

    @staticmethod
    def _can_write(actor: User | None) -> bool:
        return actor is not None and (
            not settings.REQUIRE_EMAIL_VERIFICATION or actor.email_verified
        )

    def can_create_issue(self, actor: User | None) -> bool:
        return self._can_write(actor)

    @classmethod
    def _can_moderate(cls, actor: User | None) -> bool:
        return (
            actor is not None
            and cls._can_write(actor)
            and actor.has_permission("plugin:manage")
        )

    def _can_manage_issue(
        self,
        issue: PluginIssue,
        *,
        plugin: Plugin,
        actor: User | None,
    ) -> bool:
        if actor is None:
            return False
        if not self._can_write(actor):
            return False
        if issue.is_hidden and not self._can_moderate(actor):
            return False
        return (
            actor.id == issue.author_id
            or actor.id == plugin.author_id
            or self._can_moderate(actor)
        )


plugin_issue_service = PluginIssueService()
