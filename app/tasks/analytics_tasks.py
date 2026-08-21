"""Background tasks for analytics data maintenance.

Scheduled tasks for cleaning up old view logs and syncing counters.
"""

import logging
from datetime import date, timedelta

from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import AsyncSessionLocal
from app.models.analytics import PluginViewLog

logger = logging.getLogger(__name__)


async def cleanup_old_view_logs(days: int = 90) -> int:
    """Delete view logs older than N days.
    
    Prevents plugin_view_logs table from growing indefinitely.
    Should be run monthly via cron job.
    
    Args:
        days: Keep logs from last N days (default 90)
        
    Returns:
        Number of rows deleted
    """
    cutoff_date = date.today() - timedelta(days=days)
    
    async with AsyncSessionLocal() as db:
        try:
            result = await db.execute(
                delete(PluginViewLog).where(
                    PluginViewLog.viewed_at < cutoff_date
                )
            )
            await db.commit()
            
            rows_deleted = result.rowcount or 0
            logger.info(
                f"Cleaned up {rows_deleted} view logs older than {cutoff_date}"
            )
            return rows_deleted
            
        except Exception as e:
            await db.rollback()
            logger.error(f"Failed to cleanup old view logs: {e}")
            raise


async def sync_plugin_counters() -> int:
    """Batch update plugin comment_count and issue_count.
    
    Syncs counters from actual data. Can be run hourly to ensure accuracy.
    view_count is not synced here (incremented in real-time).
    
    Returns:
        Number of plugins updated
    """
    async with AsyncSessionLocal() as db:
        try:
            # Sync comment_count
            await db.execute(text("""
                UPDATE plugins p
                SET comment_count = COALESCE((
                    SELECT COUNT(*)
                    FROM conversation_messages cm
                    JOIN plugin_comment_threads pct ON cm.conversation_id = pct.conversation_id
                    WHERE pct.plugin_id = p.id
                ), 0)
            """))
            
            # Sync issue_count
            await db.execute(text("""
                UPDATE plugins p
                SET issue_count = COALESCE((
                    SELECT COUNT(*)
                    FROM plugin_issues pi
                    WHERE pi.plugin_id = p.id
                ), 0)
            """))
            
            await db.commit()
            
            logger.info("Successfully synced plugin counters")
            return 1  # Success indicator
            
        except Exception as e:
            await db.rollback()
            logger.error(f"Failed to sync plugin counters: {e}")
            raise


# Example cron schedule (to be integrated with your task scheduler):
#
# @scheduler.scheduled_job("cron", day="1", hour="2")  # 1st of month, 2am
# async def scheduled_cleanup_old_view_logs():
#     await cleanup_old_view_logs(days=90)
#
# @scheduler.scheduled_job("cron", hour="*")  # Every hour
# async def scheduled_sync_plugin_counters():
#     await sync_plugin_counters()
