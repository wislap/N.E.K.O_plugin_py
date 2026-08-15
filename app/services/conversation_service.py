from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database_dialects import conflict_insert
from app.core.time import utc_now
from app.models.conversation import (
    Conversation,
    ConversationKind,
    ConversationMessage,
    MessageFormat,
    MessageModerationEvent,
    MessageModerationState,
    ModerationAction,
)
from app.models.user import User
from app.schemas.conversation import (
    ConversationActor,
    ConversationMessageRead,
    ReplyPreview,
)


@dataclass(frozen=True)
class AppendMessageResult:
    message_id: int
    inserted: bool
    reply_author_id: int | None


@dataclass(frozen=True)
class MessagePage:
    items: list[ConversationMessageRead]
    next_cursor: int | None


class MessageIdempotencyConflictError(RuntimeError):
    pass


class ReplyTargetError(RuntimeError):
    pass


class ConversationService:
    """Persistence mechanics shared by conversation-backed product surfaces.

    Context authorization, lifecycle gates, notifications, and transaction
    commits remain with the owning product service.
    """

    async def create_with_initial_message(
        self,
        db: AsyncSession,
        *,
        kind: ConversationKind,
        actor_id: int,
        body: str,
    ) -> Conversation:
        now = utc_now()
        conversation = Conversation(
            kind=kind,
            message_count=1,
            last_message_at=now,
            created_at=now,
            updated_at=now,
        )
        db.add(conversation)
        await db.flush()
        db.add(
            ConversationMessage(
                conversation_id=conversation.id,
                author_id=actor_id,
                client_message_id=str(uuid4()),
                body=body,
                format=MessageFormat.PLAIN,
                moderation_state=MessageModerationState.VISIBLE,
                created_at=now,
            )
        )
        await db.flush()
        return conversation

    async def append_message(
        self,
        db: AsyncSession,
        *,
        conversation_id: int,
        actor_id: int,
        body: str,
        reply_to_id: int | None,
        client_message_id: UUID,
    ) -> AppendMessageResult:
        request_id = str(client_message_id)
        replay = await self.find_replay(
            db,
            conversation_id=conversation_id,
            actor_id=actor_id,
            body=body,
            reply_to_id=reply_to_id,
            client_message_id=client_message_id,
        )
        if replay is not None:
            return replay

        reply_author_id = await self._reply_author_id(
            db,
            conversation_id=conversation_id,
            reply_to_id=reply_to_id,
        )
        now = utc_now()
        inserted_id = await db.scalar(
            conflict_insert(db, ConversationMessage)
            .values(
                conversation_id=conversation_id,
                author_id=actor_id,
                reply_to_id=reply_to_id,
                client_message_id=request_id,
                body=body,
                format=MessageFormat.PLAIN,
                moderation_state=MessageModerationState.VISIBLE,
                created_at=now,
            )
            .on_conflict_do_nothing(
                index_elements=["author_id", "client_message_id"]
            )
            .returning(ConversationMessage.id)
        )
        if inserted_id is None:
            concurrent = await self._message_by_request_id(
                db,
                actor_id=actor_id,
                request_id=request_id,
            )
            if concurrent is None:
                raise RuntimeError("message replay disappeared after conflict")
            self._validate_replay(
                concurrent,
                conversation_id=conversation_id,
                body=body,
                reply_to_id=reply_to_id,
            )
            return AppendMessageResult(
                message_id=concurrent.id,
                inserted=False,
                reply_author_id=reply_author_id,
            )

        await db.execute(
            update(Conversation)
            .where(Conversation.id == conversation_id)
            .values(
                message_count=Conversation.message_count + 1,
                last_message_at=now,
                updated_at=now,
            )
        )
        return AppendMessageResult(
            message_id=inserted_id,
            inserted=True,
            reply_author_id=reply_author_id,
        )

    async def find_replay(
        self,
        db: AsyncSession,
        *,
        conversation_id: int,
        actor_id: int,
        body: str,
        reply_to_id: int | None,
        client_message_id: UUID,
    ) -> AppendMessageResult | None:
        existing = await self._message_by_request_id(
            db,
            actor_id=actor_id,
            request_id=str(client_message_id),
        )
        if existing is None:
            return None
        self._validate_replay(
            existing,
            conversation_id=conversation_id,
            body=body,
            reply_to_id=reply_to_id,
        )
        return AppendMessageResult(
            message_id=existing.id,
            inserted=False,
            reply_author_id=await self._reply_author_id(
                db,
                conversation_id=conversation_id,
                reply_to_id=reply_to_id,
            ),
        )

    async def moderate_message(
        self,
        db: AsyncSession,
        *,
        conversation_id: int,
        message_id: int,
        actor_id: int,
        hidden: bool,
        reason: str | None,
    ) -> int:
        message = (
            await db.execute(
                select(ConversationMessage)
                .where(
                    ConversationMessage.id == message_id,
                    ConversationMessage.conversation_id == conversation_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if message is None:
            raise LookupError("conversation message not found")

        target_state = (
            MessageModerationState.HIDDEN
            if hidden
            else MessageModerationState.VISIBLE
        )
        if message.moderation_state != target_state:
            now = utc_now()
            message.moderation_state = target_state
            message.hidden_at = now if hidden else None
            message.hidden_by_id = actor_id if hidden else None
            db.add(
                MessageModerationEvent(
                    message_id=message.id,
                    actor_id=actor_id,
                    action=(
                        ModerationAction.HIDE if hidden else ModerationAction.UNHIDE
                    ),
                    reason=reason,
                    created_at=now,
                )
            )
        return message.id

    async def get_message(
        self,
        db: AsyncSession,
        *,
        message_id: int,
        can_moderate: bool,
        force_hidden: bool = False,
    ) -> ConversationMessageRead:
        message = (
            await db.execute(
                select(ConversationMessage)
                .options(selectinload(ConversationMessage.author))
                .where(ConversationMessage.id == message_id)
            )
        ).scalar_one()
        reply_to = None
        if message.reply_to_id is not None:
            reply_to = (
                await db.execute(
                    select(ConversationMessage)
                    .options(selectinload(ConversationMessage.author))
                    .where(ConversationMessage.id == message.reply_to_id)
                )
            ).scalar_one()
        return self._message(
            message,
            reply_to=reply_to,
            can_moderate=can_moderate,
            force_hidden=force_hidden,
        )

    async def list_messages(
        self,
        db: AsyncSession,
        *,
        conversation_id: int,
        can_moderate: bool,
        after_id: int | None,
        limit: int,
        force_hidden: bool = False,
    ) -> MessagePage:
        query = (
            select(ConversationMessage)
            .options(selectinload(ConversationMessage.author))
            .where(ConversationMessage.conversation_id == conversation_id)
            .order_by(ConversationMessage.id.asc())
            .limit(limit + 1)
        )
        if after_id is not None:
            query = query.where(ConversationMessage.id > after_id)
        rows = list((await db.execute(query)).scalars())
        has_next = len(rows) > limit
        visible_rows = rows[:limit]

        visible_by_id = {message.id: message for message in visible_rows}
        missing_reply_ids = {
            message.reply_to_id
            for message in visible_rows
            if message.reply_to_id is not None
            and message.reply_to_id not in visible_by_id
        }
        if missing_reply_ids:
            reply_rows = list(
                (
                    await db.execute(
                        select(ConversationMessage)
                        .options(selectinload(ConversationMessage.author))
                        .where(
                            ConversationMessage.conversation_id == conversation_id,
                            ConversationMessage.id.in_(missing_reply_ids),
                        )
                    )
                ).scalars()
            )
            visible_by_id.update({message.id: message for message in reply_rows})

        return MessagePage(
            items=[
                self._message(
                    message,
                    reply_to=visible_by_id.get(message.reply_to_id),
                    can_moderate=can_moderate,
                    force_hidden=force_hidden,
                )
                for message in visible_rows
            ],
            next_cursor=(visible_rows[-1].id if has_next and visible_rows else None),
        )

    async def _message_by_request_id(
        self,
        db: AsyncSession,
        *,
        actor_id: int,
        request_id: str,
    ) -> ConversationMessage | None:
        return (
            await db.execute(
                select(ConversationMessage).where(
                    ConversationMessage.author_id == actor_id,
                    ConversationMessage.client_message_id == request_id,
                )
            )
        ).scalar_one_or_none()

    @staticmethod
    def _validate_replay(
        message: ConversationMessage,
        *,
        conversation_id: int,
        body: str,
        reply_to_id: int | None,
    ) -> None:
        if (
            message.conversation_id != conversation_id
            or message.body != body
            or message.reply_to_id != reply_to_id
        ):
            raise MessageIdempotencyConflictError(
                "client_message_id has already been used for another message"
            )

    @staticmethod
    async def _reply_author_id(
        db: AsyncSession,
        *,
        conversation_id: int,
        reply_to_id: int | None,
    ) -> int | None:
        if reply_to_id is None:
            return None
        reply_author_id = await db.scalar(
            select(ConversationMessage.author_id).where(
                ConversationMessage.id == reply_to_id,
                ConversationMessage.conversation_id == conversation_id,
            )
        )
        if reply_author_id is None:
            raise ReplyTargetError("reply target is not in this conversation")
        return reply_author_id

    @staticmethod
    def _actor(user: User) -> ConversationActor:
        return ConversationActor.model_validate(user)

    def _message(
        self,
        message: ConversationMessage,
        *,
        reply_to: ConversationMessage | None,
        can_moderate: bool,
        force_hidden: bool = False,
    ) -> ConversationMessageRead:
        is_hidden = (
            force_hidden
            or message.moderation_state == MessageModerationState.HIDDEN
        )
        reply_preview = None
        if reply_to is not None:
            reply_hidden = (
                force_hidden
                or reply_to.moderation_state == MessageModerationState.HIDDEN
            )
            reply_preview = ReplyPreview(
                id=reply_to.id,
                author=self._actor(reply_to.author),
                body=reply_to.body if can_moderate or not reply_hidden else None,
                is_hidden=reply_hidden,
            )
        return ConversationMessageRead(
            id=message.id,
            author=self._actor(message.author),
            reply_to=reply_preview,
            body=message.body if can_moderate or not is_hidden else None,
            is_hidden=is_hidden,
            created_at=message.created_at,
            can_hide=can_moderate and not is_hidden,
            can_unhide=can_moderate and is_hidden,
        )


conversation_service = ConversationService()
