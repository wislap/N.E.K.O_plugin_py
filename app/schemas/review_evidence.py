from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.plugin_submission import ReviewCommentSeverity
from app.models.review_evidence import ReviewEvidenceSource, ReviewEvidenceStatus


class ReviewEvidenceFinding(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tool: str
    rule_id: str | None
    severity: ReviewCommentSeverity
    target_path: str | None
    start_line: int | None
    end_line: int | None
    message: str
    fingerprint: str | None


class ReviewEvidenceRun(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    snapshot_id: int
    check_id: str
    source: ReviewEvidenceSource
    provider: str
    external_run_id: str
    commit_sha: str
    status: ReviewEvidenceStatus
    config_version: str
    diagnostic_code: str | None
    report_digest: str
    details_url: str | None
    completed_at: datetime
    created_at: datetime
    findings: list[ReviewEvidenceFinding] = Field(default_factory=list)

    @field_validator("completed_at", "created_at", mode="before")
    @classmethod
    def attach_utc_to_database_timestamps(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class ReviewEvidenceCollection(BaseModel):
    snapshot_id: int
    commit_sha: str | None
    runs: list[ReviewEvidenceRun] = Field(default_factory=list)


class ReviewEvidenceWaiverCreate(BaseModel):
    reason: str = Field(min_length=10, max_length=2000)


class ReviewEvidenceWaiver(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    evidence_run_id: int
    actor_id: int
    reason: str
    created_at: datetime
    revoked_at: datetime | None
    revoked_by: int | None

    @field_validator("created_at", "revoked_at", mode="before")
    @classmethod
    def attach_utc_to_waiver_timestamps(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
