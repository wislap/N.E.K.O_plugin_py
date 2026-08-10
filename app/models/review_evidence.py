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
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship

from app.core.database import Base
from app.core.time import utc_now
from app.models.plugin_submission import ReviewCommentSeverity
from app.models.review_check import PLUGIN_VERIFY_CHECK_ID


class ReviewEvidenceSource(str, enum.Enum):
    DETERMINISTIC = "deterministic"
    AI = "ai"


class ReviewEvidenceStatus(str, enum.Enum):
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"


class ReviewEvidenceRun(Base):
    __tablename__ = "plugin_review_evidence_runs"
    __table_args__ = (
        UniqueConstraint(
            "source",
            "provider",
            "external_run_id",
            name="uq_review_evidence_external_run",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    snapshot_id = Column(
        Integer,
        ForeignKey("plugin_submission_snapshots.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source = Column(Enum(ReviewEvidenceSource), nullable=False, index=True)
    check_id = Column(
        String(120),
        nullable=False,
        default=PLUGIN_VERIFY_CHECK_ID,
        server_default=PLUGIN_VERIFY_CHECK_ID,
        index=True,
    )
    provider = Column(String(100), nullable=False)
    external_run_id = Column(String(255), nullable=False)
    commit_sha = Column(String(64), nullable=False, index=True)
    status = Column(Enum(ReviewEvidenceStatus), nullable=False, index=True)
    config_version = Column(String(120), nullable=False)
    diagnostic_code = Column(String(80), nullable=True)
    report_digest = Column(String(64), nullable=False)
    details_url = Column(String(500), nullable=True)
    completed_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    snapshot = relationship("PluginSubmissionSnapshot")
    findings = relationship(
        "ReviewEvidenceFinding",
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="ReviewEvidenceFinding.id",
    )


class ReviewEvidenceWaiver(Base):
    __tablename__ = "plugin_review_evidence_waivers"
    __table_args__ = (
        Index(
            "uq_review_evidence_waivers_active_run",
            "evidence_run_id",
            unique=True,
            sqlite_where=text("revoked_at IS NULL"),
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    evidence_run_id = Column(
        Integer,
        ForeignKey("plugin_review_evidence_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    revoked_at = Column(DateTime, nullable=True)
    revoked_by = Column(Integer, ForeignKey("users.id"), nullable=True)

    evidence_run = relationship("ReviewEvidenceRun")


class ReviewEvidenceFinding(Base):
    __tablename__ = "plugin_review_evidence_findings"

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(
        Integer,
        ForeignKey("plugin_review_evidence_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tool = Column(String(100), nullable=False, index=True)
    rule_id = Column(String(160), nullable=True)
    severity = Column(Enum(ReviewCommentSeverity), nullable=False, index=True)
    target_path = Column(String(500), nullable=True)
    start_line = Column(Integer, nullable=True)
    end_line = Column(Integer, nullable=True)
    message = Column(Text, nullable=False)
    fingerprint = Column(String(255), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    run = relationship("ReviewEvidenceRun", back_populates="findings")
