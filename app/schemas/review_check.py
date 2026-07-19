from __future__ import annotations

import enum
from datetime import UTC, datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.review_evidence import ReviewEvidenceWaiver


class ReviewCheckState(str, enum.Enum):
    NOT_STARTED = "not_started"
    QUEUED = "queued"
    RUNNING = "running"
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
    state: ReviewCheckState
    finding_count: int = 0
    job_id: int | None = None
    evidence_run_id: int | None = None
    config_version: str | None = None
    completed_at: datetime | None = None
    waiver: ReviewEvidenceWaiver | None = None
    failure_message: str | None = None

    @field_validator("completed_at", mode="before")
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
