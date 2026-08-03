from __future__ import annotations

import enum
from datetime import UTC, datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.review_evidence import ReviewEvidenceWaiver


class ReviewCheckExecutionState(str, enum.Enum):
    IDLE = "idle"
    QUEUED = "queued"
    RUNNING = "running"


class ReviewCheckConclusion(str, enum.Enum):
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    WAIVED = "waived"
    STALE = "stale"


class ReviewCheckRow(BaseModel):
    check_id: str
    label: str
    category: str
    required: bool
    blocking: bool
    waivable: bool
    waiver_eligible: bool = False
    execution_state: ReviewCheckExecutionState
    conclusion: ReviewCheckConclusion | None = None
    finding_count: int = 0
    job_id: int | None = None
    attempt_count: int = 0
    max_attempts: int = 1
    next_retry_at: datetime | None = None
    evidence_run_id: int | None = None
    config_version: str | None = None
    completed_at: datetime | None = None
    waiver: ReviewEvidenceWaiver | None = None
    failure_message: str | None = None
    diagnostic_code: str | None = None
    diagnostic_message: str | None = None
    details_url: str | None = None
    last_checked_at: datetime | None = None

    @field_validator(
        "completed_at",
        "next_retry_at",
        "last_checked_at",
        mode="before",
    )
    @classmethod
    def attach_utc_to_database_timestamp(
        cls,
        value: datetime | None,
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class ReviewCheckMatrix(BaseModel):
    snapshot_id: int
    commit_sha: str
    checks: list[ReviewCheckRow] = Field(default_factory=list)
