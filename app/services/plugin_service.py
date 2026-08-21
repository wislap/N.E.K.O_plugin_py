from app.i18n import tr
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import String, case, cast, exists, select, func, and_, or_, desc, asc, delete, update
from sqlalchemy.orm import selectinload
from typing import Optional, List
from datetime import timedelta

from app.models.plugin import Plugin, PluginStatus
from app.models.plugin_like import PluginLike
from app.models.category import Category
from app.models.zone import Zone
from app.models.plugin_signature import PluginSignature
from app.services.public_catalog_projection import public_catalog_ratings_option
from app.models.plugin_submission import PluginSubmission
from app.core.database_dialects import conflict_insert
from app.core.time import utc_now
from app.schemas.plugin import PluginUpdate, PluginSearchParams
from app.schemas.common import PaginatedResponse
from app.utils.plugin_validator import validate_github_repository_icon_url


class PluginService:

    @staticmethod
    def _literal_contains_pattern(value: str) -> str:
        escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return f"%{escaped}%"

    @staticmethod
    def _tag_search_filter(db: AsyncSession, pattern: str):
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            tag_values = func.json_array_elements_text(Plugin.tags).table_valued(
                "value"
            ).alias("plugin_tag")
        elif dialect == "sqlite":
            tag_values = func.json_each(Plugin.tags).table_valued(
                "key", "value"
            ).alias("plugin_tag")
        else:
            return cast(Plugin.tags, String).ilike(pattern, escape="\\")
        return exists(
            select(1)
            .select_from(tag_values)
            .where(cast(tag_values.c.value, String).ilike(pattern, escape="\\"))
            .correlate(Plugin)
        )

    @staticmethod
    async def get_public_market_stats(db: AsyncSession) -> dict[str, int]:
        week_ago = utc_now() - timedelta(days=7)
        row = (
            await db.execute(
                select(
                    func.count(Plugin.id),
                    func.coalesce(func.sum(Plugin.download_count), 0),
                    func.count(func.distinct(Plugin.author_id)),
                    func.coalesce(
                        func.sum(case((Plugin.created_at >= week_ago, 1), else_=0)),
                        0,
                    ),
                ).where(Plugin.status == PluginStatus.APPROVED)
            )
        ).one()
        return {
            "total_plugins": int(row[0]),
            "total_downloads": int(row[1]),
            "active_developers": int(row[2]),
            "new_plugins_this_week": int(row[3]),
        }
    
    @staticmethod
    async def get_plugin_by_id(db: AsyncSession, plugin_id: int) -> Optional[Plugin]:
        """通过ID获取插件"""
        result = await db.execute(
            select(Plugin)
            .options(
                selectinload(Plugin.categories),
                selectinload(Plugin.author),
                selectinload(Plugin.zone),
                selectinload(Plugin.ratings),
            )
            .where(Plugin.id == plugin_id)
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def has_user_liked(db: AsyncSession, plugin_id: int, user_id: int) -> bool:
        result = await db.execute(
            select(PluginLike.id).where(
                and_(PluginLike.plugin_id == plugin_id, PluginLike.user_id == user_id)
            )
        )
        return result.scalar_one_or_none() is not None

    @staticmethod
    async def attach_liked_by_current_user(
        db: AsyncSession,
        plugins: List[Plugin],
        user_id: Optional[int],
    ) -> None:
        if not user_id:
            for plugin in plugins:
                plugin.__dict__["liked_by_current_user"] = False
            return

        plugin_ids = [plugin.id for plugin in plugins]
        if not plugin_ids:
            return

        result = await db.execute(
            select(PluginLike.plugin_id).where(
                and_(PluginLike.user_id == user_id, PluginLike.plugin_id.in_(plugin_ids))
            )
        )
        liked_ids = set(result.scalars().all())
        for plugin in plugins:
            plugin.__dict__["liked_by_current_user"] = plugin.id in liked_ids
    
    @staticmethod
    async def get_plugin_by_slug(db: AsyncSession, slug: str) -> Optional[Plugin]:
        """通过slug获取插件"""
        result = await db.execute(
            select(Plugin)
            .options(
                selectinload(Plugin.categories),
                selectinload(Plugin.author),
                selectinload(Plugin.zone),
                selectinload(Plugin.ratings),
            )
            .where(Plugin.slug == slug)
        )
        return result.scalar_one_or_none()
    
    @staticmethod
    async def get_plugins(
        db: AsyncSession,
        params: PluginSearchParams,
        page: int = 1,
        page_size: int = 20,
        include_unpublished: bool = False,
        author_id: int | None = None,
    ) -> PaginatedResponse:
        """获取插件列表（支持搜索和筛选）"""
        query = select(Plugin).options(
            selectinload(Plugin.categories),
            selectinload(Plugin.zone),
            public_catalog_ratings_option(),
        )
        
        # 构建过滤条件
        filters = []
        
        # 状态过滤 - 公开列表默认只显示已通过的，管理员列表可查看全部状态。
        if params.status:
            filters.append(Plugin.status == params.status)
        elif not include_unpublished:
            filters.append(Plugin.status == PluginStatus.APPROVED)
        
        # 关键词搜索
        if params.q:
            search_pattern = PluginService._literal_contains_pattern(params.q)
            search_filter = or_(
                Plugin.name.ilike(search_pattern, escape="\\"),
                Plugin.description.ilike(search_pattern, escape="\\"),
                Plugin.short_description.ilike(search_pattern, escape="\\"),
                Plugin.author_name.ilike(search_pattern, escape="\\"),
                PluginService._tag_search_filter(db, search_pattern),
            )
            filters.append(search_filter)
        
        # 作者筛选
        if params.author_id is not None:
            filters.append(Plugin.author_id == params.author_id)
        elif params.author:
            filters.append(Plugin.author_name == params.author)
        if author_id is not None:
            filters.append(Plugin.author_id == author_id)
        
        # 推荐插件筛选
        if params.featured_only:
            filters.append(Plugin.is_featured > 0)
        
        # 应用过滤条件
        if filters:
            query = query.where(and_(*filters))
        
        # 分类筛选（需要join）
        if params.category:
            query = query.join(Plugin.categories).where(Category.slug == params.category)
        if params.zone:
            query = query.join(Plugin.zone).where(Zone.slug == params.zone)
        
        # 获取总数
        count_query = select(func.count()).select_from(query.subquery())
        total_result = await db.execute(count_query)
        total = total_result.scalar()
        
        # 排序
        if params.sort_by == "catalog":
            query = query.order_by(
                desc(Plugin.is_featured),
                desc(Plugin.download_count),
                desc(Plugin.created_at),
                desc(Plugin.id),
            )
        else:
            sort_field = getattr(Plugin, params.sort_by or "created_at")
            if params.sort_order == "asc":
                query = query.order_by(asc(sort_field), asc(Plugin.id))
            else:
                query = query.order_by(desc(sort_field), desc(Plugin.id))
        
        # 分页
        offset = (page - 1) * page_size
        query = query.offset(offset).limit(page_size)
        
        result = await db.execute(query)
        plugins = result.scalars().all()
        
        total_pages = (total + page_size - 1) // page_size
        
        return PaginatedResponse(
            items=list(plugins),
            total=total,
            page=page,
            page_size=page_size,
            total_pages=total_pages,
            has_next=page < total_pages,
            has_prev=page > 1
        )

    @staticmethod
    async def get_plugins_by_author(
        db: AsyncSession,
        author_id: int
    ) -> List[Plugin]:
        """获取指定作者的所有插件"""
        result = await db.execute(
            select(Plugin)
            .options(
                selectinload(Plugin.categories),
                selectinload(Plugin.zone),
                selectinload(Plugin.ratings),
            )
            .where(Plugin.author_id == author_id)
            .order_by(desc(Plugin.created_at))
        )
        return list(result.scalars().all())
    
    @staticmethod
    async def update_plugin(
        db: AsyncSession,
        plugin: Plugin,
        update_data: PluginUpdate
    ) -> Plugin:
        """更新插件"""
        update_dict = update_data.model_dump(exclude_unset=True)

        # Icon resources are loaded by every marketplace visitor. Restrict them to
        # the plugin's own GitHub repository instead of accepting arbitrary hosts.
        if {"icon_url", "repo_url"} & update_dict.keys():
            icon_url = update_dict.get("icon_url", plugin.icon_url)
            repo_url = update_dict.get("repo_url", plugin.repo_url)
            if icon_url:
                if not repo_url:
                    raise ValueError("设置图标时必须同时设置 GitHub 仓库地址")
                validate_github_repository_icon_url(icon_url, repo_url)

        # 处理分类更新
        category_ids = update_dict.pop('category_ids', None)
        zone_slug = update_dict.pop('zone_slug', None)
        if category_ids is not None:
            categories_result = await db.execute(
                select(Category).where(Category.id.in_(category_ids))
            )
            categories = categories_result.scalars().all()
            plugin.categories = list(categories)

        if zone_slug is not None:
            from app.services.zone_service import ZoneService

            zone = await ZoneService.get_zone_by_slug(db, zone_slug)
            if not zone:
                raise ValueError(tr('api.auto.plugin_service.partitionValueDoesNotExist', value1=zone_slug))
            plugin.zone_id = zone.id
        
        # 更新其他字段
        for field, value in update_dict.items():
            setattr(plugin, field, value)
        
        plugin.updated_at = utc_now()
        await db.commit()
        await db.refresh(plugin)
        return plugin
    
    @staticmethod
    async def delete_plugin(db: AsyncSession, plugin: Plugin) -> None:
        """删除插件"""
        await db.execute(
            update(PluginSubmission)
            .where(PluginSubmission.plugin_id == plugin.id)
            .values(plugin_id=None)
        )
        await db.execute(delete(PluginSignature).where(PluginSignature.plugin_id == plugin.id))
        await db.delete(plugin)
        await db.commit()
    
    @staticmethod
    async def approve_plugin(db: AsyncSession, plugin: Plugin) -> Plugin:
        """审核通过插件"""
        plugin.status = PluginStatus.APPROVED
        plugin.published_at = utc_now()
        await db.commit()
        await db.refresh(plugin)
        return plugin
    
    @staticmethod
    async def increment_download_count(db: AsyncSession, plugin_id: int) -> None:
        """增加下载计数"""
        await db.execute(
            update(Plugin)
            .where(Plugin.id == plugin_id)
            .values(download_count=Plugin.download_count + 1)
        )
        await db.commit()

    @staticmethod
    async def set_like(db: AsyncSession, plugin_id: int, user_id: int, liked: bool) -> tuple[bool, int]:
        plugin = await db.get(Plugin, plugin_id)
        if not plugin:
            raise ValueError(tr('api.auto.signature_service.pluginDoesNotExist'))

        if liked:
            mutation = await db.execute(
                conflict_insert(db, PluginLike)
                .values(plugin_id=plugin_id, user_id=user_id)
                .on_conflict_do_nothing(
                    index_elements=[PluginLike.plugin_id, PluginLike.user_id]
                )
            )
            if mutation.rowcount == 1:
                await db.execute(
                    update(Plugin)
                    .where(Plugin.id == plugin_id)
                    .values(likes=func.coalesce(Plugin.likes, 0) + 1)
                )
        else:
            mutation = await db.execute(
                delete(PluginLike).where(
                    and_(
                        PluginLike.plugin_id == plugin_id,
                        PluginLike.user_id == user_id,
                    )
                )
            )
            if mutation.rowcount == 1:
                current_likes = func.coalesce(Plugin.likes, 0)
                await db.execute(
                    update(Plugin)
                    .where(Plugin.id == plugin_id)
                    .values(
                        likes=case(
                            (current_likes > 0, current_likes - 1),
                            else_=0,
                        )
                    )
                )

        await db.commit()
        likes = await db.scalar(select(Plugin.likes).where(Plugin.id == plugin_id))
        return liked, likes or 0
    
    @staticmethod
    async def update_rating(db: AsyncSession, plugin_id: int, commit: bool = True) -> None:
        """更新插件评分"""
        from app.models.review import Review

        await db.flush()
        result = await db.execute(
            select(func.avg(Review.rating), func.count(Review.id))
            .where(Review.plugin_id == plugin_id)
        )
        avg_rating, count = result.one()
        
        plugin = await PluginService.get_plugin_by_id(db, plugin_id)
        if plugin:
            plugin.rating_average = round(avg_rating, 2) if avg_rating else 0.0
            plugin.rating_count = count
            if commit:
                await db.commit()
    
    @staticmethod
    async def get_featured_plugins(db: AsyncSession, limit: int = 10) -> List[Plugin]:
        """获取推荐插件"""
        result = await db.execute(
            select(Plugin)
            .options(
                selectinload(Plugin.categories),
                selectinload(Plugin.zone),
                public_catalog_ratings_option(),
            )
            .where(
                and_(
                    Plugin.is_featured > 0,
                    Plugin.status == PluginStatus.APPROVED
                )
            )
            .order_by(desc(Plugin.is_featured), desc(Plugin.download_count))
            .limit(limit)
        )
        return list(result.scalars().all())
    
    @staticmethod
    async def get_popular_plugins(db: AsyncSession, limit: int = 10) -> List[Plugin]:
        """获取热门插件"""
        result = await db.execute(
            select(Plugin)
            .options(
                selectinload(Plugin.categories),
                selectinload(Plugin.zone),
                public_catalog_ratings_option(),
            )
            .where(Plugin.status == PluginStatus.APPROVED)
            .order_by(desc(Plugin.download_count))
            .limit(limit)
        )
        return list(result.scalars().all())
    
    @staticmethod
    async def get_newest_plugins(db: AsyncSession, limit: int = 10) -> List[Plugin]:
        """获取最新插件"""
        result = await db.execute(
            select(Plugin)
            .options(
                selectinload(Plugin.categories),
                selectinload(Plugin.zone),
                public_catalog_ratings_option(),
            )
            .where(Plugin.status == PluginStatus.APPROVED)
            .order_by(desc(Plugin.created_at))
            .limit(limit)
        )
        return list(result.scalars().all())
