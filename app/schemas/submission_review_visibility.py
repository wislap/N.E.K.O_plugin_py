from datetime import UTC, datetime

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.plugin_submission import ReviewCommentSeverity
from app.models.review_evidence import ReviewEvidenceStatus
from app.schemas.review_check import ReviewCheckConclusion, ReviewCheckExecutionState


class AuthorReviewCheck(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    check_id: str
    label: str
    category: str
    required: bool
    blocking: bool
    waivable: bool
    execution_state: ReviewCheckExecutionState
    conclusion: ReviewCheckConclusion | None = None
    finding_count: int = 0
    attempt_count: int = 0
    max_attempts: int = 1
    next_retry_at: datetime | None = None
    completed_at: datetime | None = None
    diagnostic_code: str | None = None
    diagnostic_message: str | None = None
    details_url: str | None = None
    last_checked_at: datetime | None = None

    @field_validator("next_retry_at", "last_checked_at", mode="before")
    @classmethod
    def attach_utc_to_retry_timestamp(
        cls,
        value: datetime | None,
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class AuthorReviewCheckMatrix(BaseModel):
    snapshot_id: int
    commit_sha: str
    checks: list[AuthorReviewCheck] = Field(default_factory=list)


class AuthorReviewFinding(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tool: str
    rule_id: str | None
    severity: ReviewCommentSeverity
    target_path: str | None
    start_line: int | None
    end_line: int | None
    message: str


class AuthorReviewEvidenceRun(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    snapshot_id: int
    check_id: str
    status: ReviewEvidenceStatus
    completed_at: datetime
    findings: list[AuthorReviewFinding] = Field(default_factory=list)

    @field_validator("completed_at", mode="before")
    @classmethod
    def attach_utc_to_database_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class AuthorReviewEvidenceCollection(BaseModel):
    snapshot_id: int
    source_snapshot_id: int
    reuse_reason: Literal["same_target_metadata_revision"] | None = None
    commit_sha: str | None
    runs: list[AuthorReviewEvidenceRun] = Field(default_factory=list)
