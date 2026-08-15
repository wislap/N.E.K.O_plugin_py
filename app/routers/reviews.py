from app.i18n import tr
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.security import require_verified_user
from app.models.user import User
from app.schemas.review import Review
from app.schemas.common import PaginatedResponse
from app.models.plugin import PluginStatus
from app.services.plugin_service import PluginService
from app.services.conversation_surface_service import conversation_surface_service

router = APIRouter()


@router.get("/plugins/{plugin_id}/reviews", response_model=PaginatedResponse[Review])
async def list_plugin_reviews(
    plugin_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db)
):
    """
    获取插件的评论列表
    """
    # 检查插件是否存在
    plugin = await PluginService.get_plugin_by_id(db, plugin_id)
    if not plugin or plugin.status != PluginStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.reviews.thePluginDoesNotExistOrHasNot3')
        )
    
    result = await conversation_surface_service.legacy_plugin_reviews(
        db,
        plugin=plugin,
        page=page,
        page_size=page_size,
    )
    return PaginatedResponse(**result)


@router.get("/plugins/{plugin_id}/reviews/distribution")
async def get_rating_distribution(
    plugin_id: int,
    db: AsyncSession = Depends(get_db)
):
    """
    用户侧星级评分已下线，保留此响应用于旧客户端兼容。
    """
    plugin = await PluginService.get_plugin_by_id(db, plugin_id)
    if not plugin or plugin.status != PluginStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.reviews.thePluginDoesNotExistOrHasNot3')
        )
    
    return {
        "distribution": {},
        "average": None,
        "total": 0
    }


@router.post("/plugins/{plugin_id}/reviews", deprecated=True)
async def create_review(
    plugin_id: int,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db)
):
    """Retired write endpoint; use the shared plugin comments API."""
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail=tr("api.auto.reviews.legacyWriteRetired"),
    )


@router.put("/reviews/{review_id}", deprecated=True)
async def update_review(
    review_id: int,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db)
):
    """Retired write endpoint; shared comments are immutable and moderatable."""
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail=tr("api.auto.reviews.legacyWriteRetired"),
    )


@router.delete("/reviews/{review_id}", deprecated=True)
async def delete_review(
    review_id: int,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db)
):
    """Retired write endpoint; administrators hide shared comments instead."""
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail=tr("api.auto.reviews.legacyWriteRetired"),
    )
