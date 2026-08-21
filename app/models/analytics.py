"""Analytics and statistics models for developer dashboard."""

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Index, Integer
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
