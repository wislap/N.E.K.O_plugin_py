"""Analytics service for developer dashboard.

Provides view tracking, weekly statistics, and plugin notifications.
All queries are optimized to avoid N+1 problems and use proper indexes.
"""

from datetime import date, timedelta
from typing import TypedDict

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utc_now
from app.models.analytics import PluginViewLog
from app.models.conversation import ConversationMessage, PluginCommentThread, PluginIssue
from app.models.plugin import Plugin


class WeekStats(TypedDict):
    """Weekly statistics for an author."""
    week_views: int
    week_comments: int
    week_issues: int


class PluginNotification(TypedDict):
    """New comments/issues notification for a single plugin."""
    plugin_id: int
    plugin_name: str
    plugin_slug: str
    new_comments: int
    new_issues: int


class AnalyticsService:
    """Lightweight analytics service for developer dashboard.
    
    Design principles:
    - All queries use indexes (O(log N) lookup)
    - Single aggregation queries to avoid N+1 problems
    - No Redis dependency in v1 (can add later for deduplication)
    - Minimal blocking on main request path
    """

    @staticmethod
    async def record_view(
        db: AsyncSession,
        plugin_id: int,
    ) -> None:
        """Record a plugin view event.
        
        Complexity:
        - INSERT: O(log N) due to primary key index
        - UPDATE: O(1) single-row update with WHERE id = X
        
        Args:
            db: Database session
            plugin_id: Plugin being viewed
        
        Note: In v1, no deduplication. Can add Redis check later if needed.
        """
        # Insert view log
        log = PluginViewLog(plugin_id=plugin_id, viewed_at=utc_now())
        db.add(log)
        
        # Increment counter
        await db.execute(
            update(Plugin)
            .where(Plugin.id == plugin_id)
            .values(view_count=Plugin.view_count + 1)
        )
        
        await db.commit()

    @staticmethod
    async def get_week_stats(
        db: AsyncSession,
        author_id: int,
    ) -> WeekStats:
        """Get weekly statistics for an author's plugins.
        
        Complexity:
        - Each query uses composite index: O(M log N)
          where M = author's plugin count, N = total records
        - Three independent queries, no N+1 problem
        
        Args:
            db: Database session
            author_id: Plugin author user ID
            
        Returns:
            Weekly view/comment/issue counts
        """
        week_ago = utc_now() - timedelta(days=7)
        
        # Query 1: Weekly views (uses ix_plugin_view_logs_plugin_viewed index)
        week_views = await db.scalar(
            select(func.count(PluginViewLog.id))
            .join(Plugin, PluginViewLog.plugin_id == Plugin.id)
            .where(
                Plugin.author_id == author_id,
                PluginViewLog.viewed_at >= week_ago,
            )
        ) or 0
        
        # Query 2: Weekly comments (uses conversation indexes)
        week_comments = await db.scalar(
            select(func.count(ConversationMessage.id))
            .join(
                PluginCommentThread,
                ConversationMessage.conversation_id == PluginCommentThread.conversation_id,
            )
            .join(Plugin, PluginCommentThread.plugin_id == Plugin.id)
            .where(
                Plugin.author_id == author_id,
                ConversationMessage.created_at >= week_ago,
            )
        ) or 0
        
        # Query 3: Weekly issues (uses ix_plugin_issues_plugin_id_id index)
        week_issues = await db.scalar(
            select(func.count(PluginIssue.id))
            .join(Plugin, PluginIssue.plugin_id == Plugin.id)
            .where(
                Plugin.author_id == author_id,
                PluginIssue.created_at >= week_ago,
            )
        ) or 0
        
        return WeekStats(
            week_views=week_views,
            week_comments=week_comments,
            week_issues=week_issues,
        )

    @staticmethod
    async def get_plugin_notifications(
        db: AsyncSession,
        author_id: int,
        days: int = 3,
    ) -> list[PluginNotification]:
        """Get new comments/issues grouped by plugin.
        
        Complexity:
        - Main query: O(M) where M = author's plugin count
        - Correlated subqueries: O(N log N) where N = recent comments/issues
        - Total: O(M + N log N)
        
        Single query approach avoids N+1 problem (no per-plugin queries).
        
        Args:
            db: Database session
            author_id: Plugin author user ID
            days: Look back N days (default 3)
            
        Returns:
            List of plugins with new comments/issues
        """
        cutoff = utc_now() - timedelta(days=days)
        
        # Single query with correlated subqueries
        result = await db.execute(
            select(
                Plugin.id,
                Plugin.name,
                Plugin.slug,
                # Correlated subquery for new comments
                select(func.count(ConversationMessage.id))
                .join(
                    PluginCommentThread,
                    ConversationMessage.conversation_id == PluginCommentThread.conversation_id,
                )
                .where(
                    PluginCommentThread.plugin_id == Plugin.id,
                    ConversationMessage.created_at >= cutoff,
                )
                .correlate(Plugin)
                .scalar_subquery()
                .label("new_comments"),
                # Correlated subquery for new issues
                select(func.count(PluginIssue.id))
                .where(
                    PluginIssue.plugin_id == Plugin.id,
                    PluginIssue.created_at >= cutoff,
                )
                .correlate(Plugin)
                .scalar_subquery()
                .label("new_issues"),
            )
            .where(Plugin.author_id == author_id)
        )
        
        # Filter and transform results
        notifications: list[PluginNotification] = []
        for row in result.all():
            new_comments = row.new_comments or 0
            new_issues = row.new_issues or 0
            
            # Only include plugins with notifications
            if new_comments > 0 or new_issues > 0:
                notifications.append(
                    PluginNotification(
                        plugin_id=row.id,
                        plugin_name=row.name,
                        plugin_slug=row.slug,
                        new_comments=new_comments,
                        new_issues=new_issues,
                    )
                )
        
        return notifications


analytics_service = AnalyticsService()
