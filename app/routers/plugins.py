from app.i18n import tr
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Literal, Optional, List

from app.core.database import get_db
from app.core.security import get_current_user, get_current_user_optional, require_verified_user
from app.models.user import User
from app.schemas.plugin import (
    PluginUpdate, PublicPluginList, PublicCatalogPluginList, PluginDetail, PluginRepositoryReadme,
    PluginSearchParams, Plugin as PluginSchema, PluginLikeState,
    PluginSortBy, PluginSortOrder, PublicMarketStats,
)
from app.schemas.common import PaginatedResponse, MessageResponse
from app.services.plugin_projection import (
    attach_latest_version,
    attach_latest_version_single,
)
from app.services.plugin_service import PluginService
from app.services.public_author_projection_service import attach_public_authors
from app.services.analytics_service import analytics_service
from app.services.repository_readme_service import repository_readme_service
from app.models.plugin import PluginStatus

router = APIRouter()
LatestChannel = Literal["stable", "beta"]


@router.get("/plugins", response_model=PaginatedResponse[PublicCatalogPluginList])
async def list_plugins(
    q: Optional[str] = Query(None, description="搜索插件名称、描述、标签或作者名"),
    category: Optional[str] = Query(None, description="分类slug"),
    zone: Optional[str] = Query(None, description="分区slug"),
    author: Optional[str] = Query(
        None,
        description="兼容筛选：Market 本地作者名；公开页面应优先使用 author_id",
    ),
    author_id: Optional[int] = Query(None, ge=1, description="作者 ID"),
    plugin_status: Optional[PluginStatus] = Query(None, alias="status", description="插件状态"),
    sort_by: PluginSortBy = Query("created_at", description="排序字段"),
    sort_order: PluginSortOrder = Query("desc", description="排序方向: asc/desc"),
    featured_only: bool = Query(False, description="仅显示推荐插件"),
    channel: LatestChannel = Query("stable", description="latest_version channel"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    """
    获取公开插件列表，支持搜索和筛选。

    公开列表只允许查看已发布插件；待审核/已拒绝插件走管理员接口。
    """
    if plugin_status and plugin_status != PluginStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=tr('api.auto.plugins.nonPublicPlugInsCanOnlyBeViewed')
        )

    params = PluginSearchParams(
        q=q,
        category=category,
        zone=zone,
        author=author,
        author_id=author_id,
        sort_by=sort_by,
        sort_order=sort_order,
        status=plugin_status,
        featured_only=featured_only
    )
    
    result = await PluginService.get_plugins(db, params, page, page_size)
    await attach_latest_version(db, result.items, channel=channel)
    await attach_public_authors(db, result.items)
    await PluginService.attach_liked_by_current_user(
        db, result.items, current_user.id if current_user else None
    )
    return result


@router.get("/plugins/stats", response_model=PublicMarketStats)
async def get_public_market_stats(db: AsyncSession = Depends(get_db)):
    """Return lightweight aggregate values used by the public home page."""
    return await PluginService.get_public_market_stats(db)


@router.get("/plugins/featured", response_model=List[PublicCatalogPluginList])
async def get_featured_plugins(
    limit: int = Query(10, ge=1, le=50),
    channel: LatestChannel = Query("stable", description="latest_version channel"),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    """
    获取推荐插件列表
    """
    plugins = await PluginService.get_featured_plugins(db, limit)
    await attach_latest_version(db, plugins, channel=channel)
    await attach_public_authors(db, plugins)
    await PluginService.attach_liked_by_current_user(
        db, plugins, current_user.id if current_user else None
    )
    return plugins


@router.get("/plugins/popular", response_model=List[PublicCatalogPluginList])
async def get_popular_plugins(
    limit: int = Query(10, ge=1, le=50),
    channel: LatestChannel = Query("stable", description="latest_version channel"),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    """
    获取热门插件列表（按下载量排序）
    """
    plugins = await PluginService.get_popular_plugins(db, limit)
    await attach_latest_version(db, plugins, channel=channel)
    await attach_public_authors(db, plugins)
    await PluginService.attach_liked_by_current_user(
        db, plugins, current_user.id if current_user else None
    )
    return plugins


@router.get("/plugins/newest", response_model=List[PublicCatalogPluginList])
async def get_newest_plugins(
    limit: int = Query(10, ge=1, le=50),
    channel: LatestChannel = Query("stable", description="latest_version channel"),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    """
    获取最新插件列表
    """
    plugins = await PluginService.get_newest_plugins(db, limit)
    await attach_latest_version(db, plugins, channel=channel)
    await attach_public_authors(db, plugins)
    await PluginService.attach_liked_by_current_user(
        db, plugins, current_user.id if current_user else None
    )
    return plugins


@router.get("/plugins/mine", response_model=List[PublicPluginList])
async def get_my_plugins(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    channel: LatestChannel = Query("stable", description="latest_version channel"),
):
    """
    获取当前用户提交的插件列表
    """
    plugins = await PluginService.get_plugins_by_author(db, current_user.id)
    await attach_latest_version(db, plugins, channel=channel)
    await attach_public_authors(db, plugins)
    await PluginService.attach_liked_by_current_user(db, plugins, current_user.id)
    return plugins


@router.get("/plugins/slug/{slug}", response_model=PluginDetail)
async def get_plugin_by_slug(
    slug: str,
    channel: LatestChannel = Query("stable", description="latest_version channel"),
    background_tasks: BackgroundTasks = BackgroundTasks(),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    """
    通过slug获取插件详情
    """
    plugin = await PluginService.get_plugin_by_slug(db, slug)
    if not plugin or plugin.status != PluginStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.reviews.thePluginDoesNotExistOrHasNot3')
        )
    
    # Record view in background (non-blocking)
    background_tasks.add_task(
        analytics_service.record_view,
        db=db,
        plugin_id=plugin.id,
    )
    
    await attach_latest_version_single(db, plugin, channel=channel)
    await attach_public_authors(db, [plugin])
    await PluginService.attach_liked_by_current_user(
        db, [plugin], current_user.id if current_user else None
    )
    return plugin


@router.get("/plugins/{plugin_id}", response_model=PluginDetail)
async def get_plugin(
    plugin_id: int,
    channel: LatestChannel = Query("stable", description="latest_version channel"),
    background_tasks: BackgroundTasks = BackgroundTasks(),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    """
    获取插件详情
    """
    plugin = await PluginService.get_plugin_by_id(db, plugin_id)
    if not plugin or plugin.status != PluginStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.reviews.thePluginDoesNotExistOrHasNot3')
        )
    
    # Record view in background (non-blocking)
    background_tasks.add_task(
        analytics_service.record_view,
        db=db,
        plugin_id=plugin.id,
    )
    
    await attach_latest_version_single(db, plugin, channel=channel)
    await attach_public_authors(db, [plugin])
    await PluginService.attach_liked_by_current_user(
        db, [plugin], current_user.id if current_user else None
    )
    return plugin


@router.get("/plugins/{plugin_id}/readme", response_model=PluginRepositoryReadme)
async def get_plugin_repository_readme(
    plugin_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Read the README from the plugin's configured source repository."""
    plugin = await PluginService.get_plugin_by_id(db, plugin_id)
    if not plugin or plugin.status != PluginStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.reviews.thePluginDoesNotExistOrHasNot3')
        )
    result = await repository_readme_service.get_for_public_plugin(db, plugin)
    return PluginRepositoryReadme(
        availability=result.availability,
        content=result.content,
        repository_url=result.repository_url,
        source_ref=result.source_ref,
    )


@router.put("/plugins/{plugin_id}", response_model=PluginSchema)
async def update_plugin(
    plugin_id: int,
    update_data: PluginUpdate,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db)
):
    """
    更新插件信息（需要插件所有者或管理员权限）
    """
    plugin = await PluginService.get_plugin_by_id(db, plugin_id)
    if not plugin:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.signature_service.pluginDoesNotExist')
        )
    
    # 检查权限
    if plugin.author_id != current_user.id and not current_user.has_permission("plugin:manage"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=tr('api.auto.plugins.noPermissionToModifyThisPlugin')
        )
    
    updated_plugin = await PluginService.update_plugin(db, plugin, update_data)
    await attach_latest_version_single(db, updated_plugin)
    return updated_plugin


@router.delete("/plugins/{plugin_id}", response_model=MessageResponse)
async def delete_plugin(
    plugin_id: int,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db)
):
    """
    删除插件（需要插件所有者或管理员权限）
    """
    plugin = await PluginService.get_plugin_by_id(db, plugin_id)
    if not plugin:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.signature_service.pluginDoesNotExist')
        )
    
    # 检查权限
    if plugin.author_id != current_user.id and not current_user.has_permission("plugin:manage"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=tr('api.auto.plugins.noPermissionToDeleteThisPlugin')
        )
    
    await PluginService.delete_plugin(db, plugin)
    return MessageResponse(message=tr('api.auto.plugins.pluginDeleted2'))


@router.post("/plugins/{plugin_id}/download", response_model=MessageResponse)
async def record_download(
    plugin_id: int,
    db: AsyncSession = Depends(get_db)
):
    """
    记录插件下载
    """
    plugin = await PluginService.get_plugin_by_id(db, plugin_id)
    if not plugin or plugin.status != PluginStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.reviews.thePluginDoesNotExistOrHasNot3')
        )
    
    await PluginService.increment_download_count(db, plugin_id)
    return MessageResponse(message=tr('api.auto.plugins.downloadHistoryHasBeenUpdated'))


@router.put("/plugins/{plugin_id}/like", response_model=PluginLikeState)
async def set_plugin_like(
    plugin_id: int,
    liked: bool = True,
    current_user: User = Depends(require_verified_user),
    db: AsyncSession = Depends(get_db),
):
    """
    点赞或取消点赞插件。
    """
    plugin = await PluginService.get_plugin_by_id(db, plugin_id)
    if not plugin or plugin.status != PluginStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.reviews.thePluginDoesNotExistOrHasNot3')
        )

    _, likes = await PluginService.set_like(db, plugin_id, current_user.id, liked)
    return PluginLikeState(plugin_id=plugin_id, liked=liked, likes=likes)
