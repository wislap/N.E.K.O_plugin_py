from sqlalchemy import Column, DateTime, ForeignKey, Integer, String

from app.core.database import Base


class ReviewWorkerInstance(Base):
    __tablename__ = "plugin_review_workers"

    worker_id = Column(String(120), primary_key=True)
    incarnation_id = Column(String(64), nullable=False, unique=True)
    current_job_id = Column(
        Integer,
        ForeignKey("plugin_review_jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    started_at = Column(DateTime, nullable=False)
    last_seen_at = Column(DateTime, nullable=False, index=True)
    stopped_at = Column(DateTime, nullable=True)
