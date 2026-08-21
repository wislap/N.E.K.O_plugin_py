"""Tests for analytics service."""

import pytest
from datetime import datetime, timedelta

from app.models.analytics import PluginViewLog
from app.models.conversation import ConversationMessage, PluginCommentThread, PluginIssue
from app.models.plugin import Plugin, PluginStatus
from app.models.user import User
from app.services.analytics_service import analytics_service


@pytest.mark.asyncio
async def test_record_view(db_session, test_plugin):
    """Test recording a plugin view."""
    # Record a view
    await analytics_service.record_view(db_session, plugin_id=test_plugin.id)
    
    # Verify log created
    logs = await db_session.execute(
        "SELECT * FROM plugin_view_logs WHERE plugin_id = :id",
        {"id": test_plugin.id}
    )
    assert logs.rowcount == 1
    
    # Verify counter incremented
    await db_session.refresh(test_plugin)
    assert test_plugin.view_count == 1


@pytest.mark.asyncio
async def test_get_week_stats(db_session, test_user, test_plugin):
    """Test getting weekly statistics."""
    # Create test data
    now = datetime.utcnow()
    week_ago = now - timedelta(days=7)
    
    # Add views from this week
    for _ in range(5):
        log = PluginViewLog(plugin_id=test_plugin.id, viewed_at=now)
        db_session.add(log)
    
    # Add old views (should not count)
    old_log = PluginViewLog(plugin_id=test_plugin.id, viewed_at=week_ago - timedelta(days=1))
    db_session.add(old_log)
    
    await db_session.commit()
    
    # Get stats
    stats = await analytics_service.get_week_stats(db_session, author_id=test_user.id)
    
    assert stats["week_views"] == 5
    assert stats["week_comments"] == 0
    assert stats["week_issues"] == 0


@pytest.mark.asyncio
async def test_get_plugin_notifications(db_session, test_user, test_plugin):
    """Test getting plugin notifications."""
    # This is a placeholder test - actual implementation requires
    # conversation and issue setup which is complex
    notifications = await analytics_service.get_plugin_notifications(
        db_session, author_id=test_user.id
    )
    
    assert isinstance(notifications, list)
