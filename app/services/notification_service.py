from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utc_now
from app.models.notification import Notification


class NotificationService:
    """站内通知服务。"""

    @staticmethod
    def add(
        db: AsyncSession,
        *,
        user_id: int,
        type: str,
        title: str,
        content: str | None = None,
        target_url: str | None = None,
        dedupe_key: str | None = None,
    ) -> Notification:
        notification = Notification(
            user_id=user_id,
            type=type,
            title=title,
            content=content,
            target_url=target_url,
            dedupe_key=dedupe_key,
        )
        db.add(notification)
        return notification

    @staticmethod
    async def add_once(
        db: AsyncSession,
        *,
        user_id: int,
        type: str,
        title: str,
        dedupe_key: str,
        content: str | None = None,
        target_url: str | None = None,
    ) -> Notification:
        normalized_key = dedupe_key.strip()
        if not normalized_key or len(normalized_key) > 255:
            raise ValueError("notification dedupe key is missing or too long")
        existing = await db.scalar(
            select(Notification).where(
                Notification.user_id == user_id,
                Notification.dedupe_key == normalized_key,
            )
        )
        if existing is not None:
            return existing
        notification = Notification(
            user_id=user_id,
            type=type,
            title=title,
            content=content,
            target_url=target_url,
            dedupe_key=normalized_key,
        )
        try:
            async with db.begin_nested():
                db.add(notification)
                await db.flush()
        except IntegrityError:
            existing = await db.scalar(
                select(Notification).where(
                    Notification.user_id == user_id,
                    Notification.dedupe_key == normalized_key,
                )
            )
            if existing is not None:
                return existing
            raise
        return notification

    @staticmethod
    async def list_for_user(
        db: AsyncSession,
        user_id: int,
        *,
        unread_only: bool = False,
        limit: int = 20,
    ) -> list[Notification]:
        query = select(Notification).where(
            Notification.user_id == user_id,
            Notification.dismissed_at.is_(None),
        )
        if unread_only:
            query = query.where(Notification.is_read.is_(False))
        result = await db.execute(
            query.order_by(Notification.created_at.desc()).limit(limit)
        )
        return list(result.scalars().all())

    @staticmethod
    async def unread_count(db: AsyncSession, user_id: int) -> int:
        result = await db.execute(
            select(func.count(Notification.id)).where(
                Notification.user_id == user_id,
                Notification.is_read.is_(False),
                Notification.dismissed_at.is_(None),
            )
        )
        return result.scalar() or 0

    @staticmethod
    async def mark_read(db: AsyncSession, user_id: int, notification_id: int) -> Notification | None:
        notification = await db.get(Notification, notification_id)
        if not notification or notification.user_id != user_id:
            return None
        if not notification.is_read:
            notification.is_read = True
            notification.read_at = utc_now()
            await db.commit()
            await db.refresh(notification)
        return notification

    @staticmethod
    async def dismiss(
        db: AsyncSession,
        user_id: int,
        notification_id: int,
    ) -> Notification | None:
        now = utc_now()
        result = await db.execute(
            update(Notification)
            .where(
                Notification.id == notification_id,
                Notification.user_id == user_id,
            )
            .values(
                dismissed_at=func.coalesce(Notification.dismissed_at, now),
                is_read=True,
                read_at=func.coalesce(Notification.read_at, now),
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            return None
        await db.commit()
        return await db.get(Notification, notification_id, populate_existing=True)

    @staticmethod
    async def mark_all_read(db: AsyncSession, user_id: int) -> int:
        result = await db.execute(
            update(Notification)
            .where(Notification.user_id == user_id, Notification.is_read.is_(False))
            .values(is_read=True, read_at=utc_now())
        )
        await db.commit()
        return result.rowcount or 0
