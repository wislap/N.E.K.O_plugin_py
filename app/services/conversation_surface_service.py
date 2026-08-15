from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.time import utc_now
from app.models.conversation import (
    Conversation,
    ConversationMessage,
    ConversationKind,
    MessageModerationState,
    PluginCommentThread,
    SubmissionReviewConversation,
)
from app.models.plugin import Plugin
from app.models.plugin_submission import (
    PluginReviewCase,
    PluginSubmission,
    SubmissionStatus,
)
from app.models.user import User
from app.schemas.conversation import ConversationMessageRead, ConversationThreadRead
from app.schemas.review import Review as LegacyReviewRead
from app.services.conversation_service import conversation_service
from app.services.notification_service import NotificationService


class SubmissionConversationReadOnlyError(RuntimeError):
    pass


class ConversationSurfaceService:
    _WRITABLE_SUBMISSION_STATUSES = {
        SubmissionStatus.SUBMITTED,
        SubmissionStatus.IN_REVIEW,
    }

    @staticmethod
    async def _serialize_sqlite_write(db: AsyncSession) -> None:
        if db.get_bind().dialect.name != "sqlite":
            return
        if db.in_transaction():
            await db.commit()
        await db.execute(text("BEGIN IMMEDIATE"))

    @staticmethod
    def _can_moderate(actor: User) -> bool:
        return actor.has_permission("plugin:manage")

    async def submission_thread(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        after_id: int | None = None,
        limit: int = 50,
    ) -> ConversationThreadRead:
        link = await db.scalar(
            select(SubmissionReviewConversation).where(
                SubmissionReviewConversation.submission_id == submission.id
            )
        )
        page = None
        if link is not None:
            page = await conversation_service.list_messages(
                db,
                conversation_id=link.conversation_id,
                can_moderate=False,
                after_id=after_id,
                limit=limit,
            )
        return ConversationThreadRead(
            messages=[] if page is None else page.items,
            next_cursor=None if page is None else page.next_cursor,
            can_reply=submission.status in self._WRITABLE_SUBMISSION_STATUSES,
            can_moderate=False,
        )

    async def add_submission_message(
        self,
        db: AsyncSession,
        *,
        submission: PluginSubmission,
        actor: User,
        is_reviewer: bool,
        body: str,
        reply_to_id: int | None,
        client_message_id: UUID,
    ) -> ConversationMessageRead:
        await self._serialize_sqlite_write(db)
        locked = (
            await db.execute(
                select(PluginSubmission)
                .where(PluginSubmission.id == submission.id)
                .with_for_update()
            )
        ).scalar_one()
        if locked.status not in self._WRITABLE_SUBMISSION_STATUSES:
            raise SubmissionConversationReadOnlyError(
                "submission conversation is read-only"
            )
        link = await self._submission_link(db, locked.id)
        result = await conversation_service.append_message(
            db,
            conversation_id=link.conversation_id,
            actor_id=actor.id,
            body=body,
            reply_to_id=reply_to_id,
            client_message_id=client_message_id,
        )
        if result.inserted:
            recipients = {locked.author_id}
            if not is_reviewer and locked.current_review_case_id is not None:
                opener = await db.scalar(
                    select(PluginReviewCase.opened_by).where(
                        PluginReviewCase.id == locked.current_review_case_id
                    )
                )
                if opener is not None:
                    recipients.add(opener)
            if result.reply_author_id is not None:
                recipients.add(result.reply_author_id)
            recipients.discard(actor.id)
            for user_id in recipients:
                admin_target = user_id != locked.author_id
                await NotificationService.add_once(
                    db,
                    user_id=user_id,
                    type="submission_conversation.message",
                    title_key="notifications.submission_conversation_message.title",
                    content_key="notifications.submission_conversation_message.content",
                    content_params={"author": actor.display_name or actor.username},
                    target_url=(
                        f"/admin/review/workspace?submission={locked.id}"
                        if admin_target
                        else f"/my/plugins?submission={locked.id}"
                    ),
                    dedupe_key=(
                        f"submission-conversation:{locked.id}:message:"
                        f"{result.message_id}:user:{user_id}"
                    ),
                )
        await db.commit()
        return await conversation_service.get_message(
            db,
            message_id=result.message_id,
            can_moderate=False,
        )

    async def plugin_comments(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        actor: User | None,
        after_id: int | None = None,
        limit: int = 50,
    ) -> ConversationThreadRead:
        link = await db.scalar(
            select(PluginCommentThread).where(
                PluginCommentThread.plugin_id == plugin.id
            )
        )
        can_moderate = actor is not None and self._can_moderate(actor)
        page = None
        if link is not None:
            page = await conversation_service.list_messages(
                db,
                conversation_id=link.conversation_id,
                can_moderate=can_moderate,
                after_id=after_id,
                limit=limit,
            )
        return ConversationThreadRead(
            messages=[] if page is None else page.items,
            next_cursor=None if page is None else page.next_cursor,
            can_reply=actor is not None
            and (
                not settings.REQUIRE_EMAIL_VERIFICATION
                or actor.email_verified
            ),
            can_moderate=can_moderate,
        )

    async def legacy_plugin_reviews(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        page: int,
        page_size: int,
    ) -> dict:
        """Project the retired flat review API from the shared comment truth source."""
        link = await db.scalar(
            select(PluginCommentThread).where(
                PluginCommentThread.plugin_id == plugin.id
            )
        )
        authors: dict[int, User] = {}
        if link is None:
            total = 0
            messages: list[ConversationMessage] = []
        else:
            total = int(
                await db.scalar(
                    select(func.count())
                    .select_from(ConversationMessage)
                    .where(
                        ConversationMessage.conversation_id == link.conversation_id
                    )
                )
                or 0
            )
            messages = list(
                (
                    await db.execute(
                        select(ConversationMessage)
                        .where(
                            ConversationMessage.conversation_id
                            == link.conversation_id
                        )
                        .order_by(ConversationMessage.id.desc())
                        .offset((page - 1) * page_size)
                        .limit(page_size)
                    )
                ).scalars()
            )
            if messages:
                author_ids = {message.author_id for message in messages}
                authors = {
                    user.id: user
                    for user in (
                        await db.execute(select(User).where(User.id.in_(author_ids)))
                    ).scalars()
                }
        items = [
            LegacyReviewRead(
                id=message.id,
                plugin_id=plugin.id,
                author_id=message.author_id,
                title=None,
                content=(
                    message.body
                    if message.moderation_state == MessageModerationState.VISIBLE
                    else None
                ),
                created_at=message.created_at,
                updated_at=message.created_at,
                author=authors.get(message.author_id),
            )
            for message in messages
        ]
        total_pages = (total + page_size - 1) // page_size
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "has_next": page < total_pages,
            "has_prev": page > 1,
        }

    async def add_plugin_comment(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        actor: User,
        body: str,
        reply_to_id: int | None,
        client_message_id: UUID,
    ) -> ConversationMessageRead:
        await self._serialize_sqlite_write(db)
        await db.execute(
            select(Plugin).where(Plugin.id == plugin.id).with_for_update()
        )
        link = await self._plugin_link(db, plugin.id)
        result = await conversation_service.append_message(
            db,
            conversation_id=link.conversation_id,
            actor_id=actor.id,
            body=body,
            reply_to_id=reply_to_id,
            client_message_id=client_message_id,
        )
        if result.inserted:
            recipients = {plugin.author_id}
            if result.reply_author_id is not None:
                recipients.add(result.reply_author_id)
            recipients.discard(actor.id)
            for user_id in recipients:
                await NotificationService.add_once(
                    db,
                    user_id=user_id,
                    type="plugin_comment.message",
                    title_key="notifications.plugin_comment_message.title",
                    content_key="notifications.plugin_comment_message.content",
                    content_params={
                        "author": actor.display_name or actor.username,
                        "plugin": plugin.name,
                    },
                    target_url=f"/plugin/{plugin.id}?tab=reviews",
                    dedupe_key=(
                        f"plugin-comment:{plugin.id}:message:{result.message_id}:"
                        f"user:{user_id}"
                    ),
                )
        await db.commit()
        return await conversation_service.get_message(
            db,
            message_id=result.message_id,
            can_moderate=self._can_moderate(actor),
        )

    async def moderate_plugin_comment(
        self,
        db: AsyncSession,
        *,
        plugin: Plugin,
        actor: User,
        message_id: int,
        hidden: bool,
        reason: str | None,
    ) -> ConversationMessageRead:
        if not self._can_moderate(actor):
            raise PermissionError("plugin comment moderation is forbidden")
        await self._serialize_sqlite_write(db)
        link = await db.scalar(
            select(PluginCommentThread).where(
                PluginCommentThread.plugin_id == plugin.id
            )
        )
        if link is None:
            raise LookupError("plugin comment thread not found")
        await conversation_service.moderate_message(
            db,
            conversation_id=link.conversation_id,
            message_id=message_id,
            actor_id=actor.id,
            hidden=hidden,
            reason=reason,
        )
        await db.commit()
        return await conversation_service.get_message(
            db,
            message_id=message_id,
            can_moderate=True,
        )

    async def _submission_link(
        self, db: AsyncSession, submission_id: int
    ) -> SubmissionReviewConversation:
        link = await db.scalar(
            select(SubmissionReviewConversation).where(
                SubmissionReviewConversation.submission_id == submission_id
            )
        )
        if link is not None:
            return link
        conversation = Conversation(
            kind=ConversationKind.SUBMISSION_REVIEW,
            message_count=0,
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        db.add(conversation)
        await db.flush()
        link = SubmissionReviewConversation(
            submission_id=submission_id,
            conversation_id=conversation.id,
            created_at=utc_now(),
        )
        db.add(link)
        await db.flush()
        return link

    async def _plugin_link(
        self, db: AsyncSession, plugin_id: int
    ) -> PluginCommentThread:
        link = await db.scalar(
            select(PluginCommentThread).where(
                PluginCommentThread.plugin_id == plugin_id
            )
        )
        if link is not None:
            return link
        conversation = Conversation(
            kind=ConversationKind.PLUGIN_COMMENTS,
            message_count=0,
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        db.add(conversation)
        await db.flush()
        link = PluginCommentThread(
            plugin_id=plugin_id,
            conversation_id=conversation.id,
            created_at=utc_now(),
        )
        db.add(link)
        await db.flush()
        return link


conversation_surface_service = ConversationSurfaceService()
