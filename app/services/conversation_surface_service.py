from __future__ import annotations

from typing import Collection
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
    ReviewFindingConversation,
    SubmissionReviewConversation,
)
from app.models.plugin import Plugin
from app.models.plugin_submission import (
    PluginReviewCase,
    PluginReviewComment,
    PluginSubmission,
    SubmissionStatus,
)
from app.models.user import User
from app.schemas.conversation import ConversationMessageRead, ConversationThreadRead
from app.schemas.plugin_submission import ReviewFindingThreadSummary
from app.schemas.review import Review as LegacyReviewRead
from app.services.conversation_service import conversation_service
from app.services.notification_service import NotificationService
from app.services.review_notification_service import author_submission_target_url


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
                        else author_submission_target_url(
                            locked.id,
                            section="messages",
                        )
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

    async def finding_thread(
        self,
        db: AsyncSession,
        *,
        finding: PluginReviewComment,
        after_id: int | None = None,
        limit: int = 50,
    ) -> ConversationThreadRead:
        """Read one review finding's thread.

        Never creates the conversation: a finding without a link row simply has
        no messages yet. Writability is the submission-level rule shared with
        the submission review surface.
        """
        link = await db.scalar(
            select(ReviewFindingConversation).where(
                ReviewFindingConversation.comment_id == finding.id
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
        submission_status = await self._finding_submission_status(db, finding)
        return ConversationThreadRead(
            messages=[] if page is None else page.items,
            next_cursor=None if page is None else page.next_cursor,
            can_reply=submission_status in self._WRITABLE_SUBMISSION_STATUSES,
            can_moderate=False,
        )

    async def finding_thread_summaries(
        self,
        db: AsyncSession,
        *,
        comment_ids: Collection[int],
    ) -> dict[int, ReviewFindingThreadSummary]:
        """Summarize many findings' threads in one query.

        List paths serialize dozens of findings at once, so the summary must not
        fan out per finding. Findings without a link row are simply absent from
        the result: their ``thread`` stays ``None``. ``message_count`` is read
        from ``Conversation.message_count`` (maintained by
        ``conversation_service.append_message``), never recounted.
        ``can_reply`` is the same submission-level rule the write path enforces.
        """
        ids = {int(comment_id) for comment_id in comment_ids}
        if not ids:
            return {}
        rows = await db.execute(
            select(
                ReviewFindingConversation.comment_id,
                ReviewFindingConversation.conversation_id,
                Conversation.message_count,
                Conversation.last_message_at,
                PluginSubmission.status,
            )
            .join(
                Conversation,
                Conversation.id == ReviewFindingConversation.conversation_id,
            )
            .join(
                PluginReviewComment,
                PluginReviewComment.id == ReviewFindingConversation.comment_id,
            )
            .join(
                PluginReviewCase,
                PluginReviewCase.id == PluginReviewComment.case_id,
            )
            .join(
                PluginSubmission,
                PluginSubmission.id == PluginReviewCase.submission_id,
            )
            .where(ReviewFindingConversation.comment_id.in_(ids))
        )
        return {
            comment_id: ReviewFindingThreadSummary(
                conversation_id=conversation_id,
                message_count=message_count or 0,
                last_message_at=last_message_at,
                can_reply=submission_status in self._WRITABLE_SUBMISSION_STATUSES,
            )
            for (
                comment_id,
                conversation_id,
                message_count,
                last_message_at,
                submission_status,
            ) in rows.all()
        }

    async def add_finding_message(
        self,
        db: AsyncSession,
        *,
        finding: PluginReviewComment,
        actor: User,
        is_reviewer: bool,
        body: str,
        reply_to_id: int | None,
        client_message_id: UUID,
    ) -> ConversationMessageRead:
        await self._serialize_sqlite_write(db)
        submission_id = await self._finding_submission_id(db, finding)
        if submission_id is None:
            raise LookupError("review finding not found")
        locked = (
            await db.execute(
                select(PluginSubmission)
                .where(PluginSubmission.id == submission_id)
                .with_for_update()
            )
        ).scalar_one()
        if locked.status not in self._WRITABLE_SUBMISSION_STATUSES:
            raise SubmissionConversationReadOnlyError(
                "review finding conversation is read-only"
            )
        link = await self._finding_link(db, finding.id)
        result = await conversation_service.append_message(
            db,
            conversation_id=link.conversation_id,
            actor_id=actor.id,
            body=body,
            reply_to_id=reply_to_id,
            client_message_id=client_message_id,
        )
        if result.inserted:
            # The other side of this one finding's thread: a reviewer message is
            # for the author, an author message is for the reviewer who owns the
            # case this finding belongs to. Replaying the same
            # ``client_message_id`` never reaches here, so an idempotent retry
            # cannot stage a second round of notifications.
            recipients: set[int] = set()
            if is_reviewer:
                recipients.add(locked.author_id)
            else:
                opener = await db.scalar(
                    select(PluginReviewCase.opened_by).where(
                        PluginReviewCase.id == finding.case_id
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
                    type="review_finding_conversation.message",
                    title_key=(
                        "notifications.review_finding_conversation_message.title"
                    ),
                    content_key=(
                        "notifications.review_finding_conversation_message.content"
                    ),
                    content_params={"author": actor.display_name or actor.username},
                    # Both sides land on the finding itself, each through its own
                    # surface: the author's submission detail opens the review
                    # feedback section with this finding preselected, the
                    # reviewer's workspace carries the same ``finding`` param so
                    # it can expand this finding's thread instead of stopping at
                    # the submission.
                    target_url=(
                        f"/admin/review/workspace?submission={locked.id}"
                        f"&finding={finding.id}"
                        if admin_target
                        else author_submission_target_url(
                            locked.id,
                            section="feedback",
                            finding_id=finding.id,
                        )
                    ),
                    dedupe_key=(
                        f"review-finding-conversation:{finding.id}:message:"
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

    async def _finding_link(
        self, db: AsyncSession, comment_id: int
    ) -> ReviewFindingConversation:
        link = await db.scalar(
            select(ReviewFindingConversation).where(
                ReviewFindingConversation.comment_id == comment_id
            )
        )
        if link is not None:
            return link
        conversation = Conversation(
            kind=ConversationKind.REVIEW_FINDING,
            message_count=0,
            created_at=utc_now(),
            updated_at=utc_now(),
        )
        db.add(conversation)
        await db.flush()
        link = ReviewFindingConversation(
            comment_id=comment_id,
            conversation_id=conversation.id,
            created_at=utc_now(),
        )
        db.add(link)
        await db.flush()
        return link

    @staticmethod
    async def _finding_submission_id(
        db: AsyncSession, finding: PluginReviewComment
    ) -> int | None:
        return await db.scalar(
            select(PluginReviewCase.submission_id).where(
                PluginReviewCase.id == finding.case_id
            )
        )

    @staticmethod
    async def _finding_submission_status(
        db: AsyncSession, finding: PluginReviewComment
    ) -> SubmissionStatus | None:
        return await db.scalar(
            select(PluginSubmission.status)
            .join(
                PluginReviewCase,
                PluginReviewCase.submission_id == PluginSubmission.id,
            )
            .where(PluginReviewCase.id == finding.case_id)
        )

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
