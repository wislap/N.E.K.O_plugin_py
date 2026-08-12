"""站内通知管理路由。"""
from app.i18n import tr
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.notification import Notification
from app.schemas.common import MessageResponse
from app.services.notification_service import NotificationService

router = APIRouter(tags=["notifications"])


@router.get("", response_model=list[Notification])
async def list_notifications(
    unread_only: bool = False,
    limit: int = 20,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取当前用户站内通知。"""
    items = await NotificationService.list_for_user(
        db,
        current_user.id,
        unread_only=unread_only,
        limit=min(max(limit, 1), 100),
    )
    return [Notification.localized(item) for item in items]


@router.get("/unread-count")
async def get_unread_count(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取当前用户未读通知数量。"""
    return {"count": await NotificationService.unread_count(db, current_user.id)}


@router.post("/{notification_id}/read", response_model=Notification)
async def mark_notification_read(
    notification_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """标记单条通知为已读。"""
    notification = await NotificationService.mark_read(db, current_user.id, notification_id)
    if not notification:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.notifications.notificationDoesNotExist2'))
    return Notification.localized(notification)


@router.post("/{notification_id}/dismiss", response_model=Notification)
async def dismiss_notification(
    notification_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """关闭单条通知，同时保留审计记录。"""
    notification = await NotificationService.dismiss(
        db,
        current_user.id,
        notification_id,
    )
    if not notification:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=tr('api.auto.notifications.notificationDoesNotExist2'))
    return Notification.localized(notification)


@router.post("/read-all", response_model=MessageResponse)
async def mark_all_notifications_read(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """标记当前用户所有通知为已读。"""
    count = await NotificationService.mark_all_read(db, current_user.id)
    return MessageResponse(message=tr('api.auto.notifications.valueNotificationsMarkedAsRead', value1=count))
