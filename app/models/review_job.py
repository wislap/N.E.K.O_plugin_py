import enum

from sqlalchemy import (
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import relationship

from app.core.database import Base
from app.core.time import utc_now
from app.models.review_check import PLUGIN_VERIFY_CHECK_ID


class ReviewJobStatus(str, enum.Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ReviewJob(Base):
    __tablename__ = "plugin_review_jobs"
    __table_args__ = (
        Index(
            "uq_plugin_review_jobs_active_snapshot_check",
            "snapshot_id",
            "check_id",
            unique=True,
            sqlite_where=text("status IN ('QUEUED', 'RUNNING')"),
            postgresql_where=text("status IN ('QUEUED', 'RUNNING')"),
        ),
        Index(
            "ix_plugin_review_jobs_claimable_queued",
            "created_at",
            "id",
            sqlite_where=text("status = 'QUEUED'"),
            postgresql_where=text("status = 'QUEUED'"),
        ),
        Index(
            "ix_plugin_review_jobs_reclaimable_running",
            "lease_expires_at",
            "created_at",
            "id",
            sqlite_where=text("status = 'RUNNING'"),
            postgresql_where=text("status = 'RUNNING'"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    snapshot_id = Column(
        Integer,
        ForeignKey("plugin_submission_snapshots.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    requested_by = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    check_id = Column(
        String(120),
        nullable=False,
        default=PLUGIN_VERIFY_CHECK_ID,
        server_default=PLUGIN_VERIFY_CHECK_ID,
        index=True,
    )
    evidence_run_id = Column(
        Integer,
        ForeignKey("plugin_review_evidence_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    status = Column(
        Enum(ReviewJobStatus),
        nullable=False,
        default=ReviewJobStatus.QUEUED,
        index=True,
    )
    attempt_count = Column(Integer, nullable=False, default=0)
    lease_token = Column(String(64), nullable=True, unique=True)
    lease_owner = Column(String(120), nullable=True)
    lease_expires_at = Column(DateTime, nullable=True, index=True)
    next_attempt_at = Column(DateTime, nullable=True, index=True)
    failure_message = Column(Text, nullable=True)
    diagnostic_code = Column(String(80), nullable=True)
    details_url = Column(String(500), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    snapshot = relationship("PluginSubmissionSnapshot")
    requester = relationship("User")
    evidence_run = relationship("ReviewEvidenceRun")
