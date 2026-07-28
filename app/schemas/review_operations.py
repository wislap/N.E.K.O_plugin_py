from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, field_validator

from app.schemas.review_maintenance import ReviewMaintenanceStats


class ReviewQueueOperations(BaseModel):
    queued: int
    running: int
    retry_scheduled: int
    next_retry_at: datetime | None
    completed_last_24h: int
    failed_last_24h: int
    terminal_last_24h: int
    failure_rate_last_24h: float
    oldest_queued_at: datetime | None

    @field_validator("oldest_queued_at", "next_retry_at", mode="before")
    @classmethod
    def attach_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return (
            value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        )


class ReviewActiveJobOperations(BaseModel):
    job_id: int
    snapshot_id: int
    check_id: str
    worker_id: str | None
    started_at: datetime | None
    lease_expires_at: datetime | None

    @field_validator("started_at", "lease_expires_at", mode="before")
    @classmethod
    def attach_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return (
            value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        )


class ReviewWorkerOperations(BaseModel):
    worker_id: str
    health: Literal["healthy", "stale", "offline"]
    activity: Literal["idle", "running", "offline"]
    current_job_id: int | None
    started_at: datetime
    last_seen_at: datetime
    stopped_at: datetime | None

    @field_validator("started_at", "last_seen_at", "stopped_at", mode="before")
    @classmethod
    def attach_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return (
            value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        )


class ReviewOperations(BaseModel):
    generated_at: datetime
    queue: ReviewQueueOperations
    active_jobs: list[ReviewActiveJobOperations]
    workers: list[ReviewWorkerOperations]
    maintenance: ReviewMaintenanceStats
