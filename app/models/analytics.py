"""Analytics and statistics models for developer dashboard."""

from sqlalchemy import BigInteger, Column, Date, DateTime, ForeignKey, Index, Integer, UniqueConstraint
from sqlalchemy.orm import relationship

from app.core.database import Base
from app.core.time import utc_now


class PluginViewLog(Base):
    """Plugin view event log.
    
    Records each plugin detail page view for analytics and trending.
    Design:
    - BigInteger ID supports billions of records
    - Minimal columns to reduce storage footprint
    - No user_id/ip to avoid privacy concerns and JOIN overhead
    - Composite index on (plugin_id, viewed_at) supports time-range queries
    """
    
    __tablename__ = "plugin_view_logs"
    
    id = Column(BigInteger, primary_key=True)
    plugin_id = Column(
        Integer,
        ForeignKey("plugins.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    viewed_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    
    # Relationship
    plugin = relationship("Plugin", back_populates="view_logs")
    
    __table_args__ = (
        # Composite index: supports "WHERE plugin_id = X AND viewed_at >= Y"
        # Query complexity: O(log N) where N = total view logs
        Index("ix_plugin_view_logs_plugin_viewed", "plugin_id", "viewed_at"),
    )
    
    def __repr__(self):
        return f"<PluginViewLog(id={self.id}, plugin_id={self.plugin_id}, viewed_at={self.viewed_at})>"


class PluginDailyStats(Base):
    """Daily aggregated statistics per plugin.
    
    Pre-aggregated data speeds up trend queries and reduces load on view_logs.
    Updated hourly for today, frozen for past dates.
    """
    
    __tablename__ = "plugin_daily_stats"
    
    id = Column(Integer, primary_key=True)
    plugin_id = Column(
        Integer,
        ForeignKey("plugins.id", ondelete="CASCADE"),
        nullable=False,
    )
    stat_date = Column(Date, nullable=False)
    
    # Daily counts
    view_count = Column(Integer, nullable=False, default=0)
    download_count = Column(Integer, nullable=False, default=0)
    comment_count = Column(Integer, nullable=False, default=0)
    issue_count = Column(Integer, nullable=False, default=0)
    
    # Timestamps
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    
    # Relationship
    plugin = relationship("Plugin", back_populates="daily_stats")
    
    __table_args__ = (
        # One row per plugin per day
        UniqueConstraint("plugin_id", "stat_date", name="uq_plugin_daily_stats_plugin_date"),
        # Supports "WHERE plugin_id = X AND stat_date >= Y ORDER BY stat_date"
        Index("ix_plugin_daily_stats_plugin_date", "plugin_id", "stat_date"),
    )
    
    def __repr__(self):
        return f"<PluginDailyStats(plugin_id={self.plugin_id}, date={self.stat_date}, views={self.view_count})>"
