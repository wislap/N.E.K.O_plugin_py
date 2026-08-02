from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, field_validator

from app.models.review_job import ReviewJobStatus


class ReviewJob(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    snapshot_id: int
    check_id: str
    requested_by: int
    evidence_run_id: int | None
    status: ReviewJobStatus
    attempt_count: int
    lease_owner: str | None
    lease_expires_at: datetime | None
    next_attempt_at: datetime | None
    failure_message: str | None
    diagnostic_code: str | None
    details_url: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None

    @field_validator(
        "lease_expires_at",
        "next_attempt_at",
        "created_at",
        "updated_at",
        "started_at",
        "completed_at",
        mode="before",
    )
    @classmethod
    def attach_utc_to_database_timestamps(
        cls,
        value: datetime | None,
    ) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
