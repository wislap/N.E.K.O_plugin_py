import enum
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator


class ReviewTimelineKind(str, enum.Enum):
    DRAFT_CREATED = "draft_created"
    REVISION_CREATED = "revision_created"
    SUBMITTED = "submitted"
    CHECK_QUEUED = "check_queued"
    CHECK_STARTED = "check_started"
    CHECK_COMPLETED = "check_completed"
    CHECK_FAILED = "check_failed"
    REVIEW_STARTED = "review_started"
    COMMENTED = "commented"
    COMMENT_UPDATED = "comment_updated"
    COMMENT_RESOLVED = "comment_resolved"
    COMMENT_REOPENED = "comment_reopened"
    WAIVER_CREATED = "waiver_created"
    WAIVER_REVOKED = "waiver_revoked"
    APPROVED = "approved"
    REJECTED = "rejected"
    CLOSED = "closed"
    REOPENED = "reopened"
    WITHDRAWN = "withdrawn"


class ReviewTimelineActor(str, enum.Enum):
    AUTHOR = "author"
    REVIEWER = "reviewer"
    SYSTEM = "system"


class ReviewTimelineNextActor(str, enum.Enum):
    AUTHOR = "author"
    REVIEWER = "reviewer"
    SYSTEM = "system"
    NONE = "none"


class ReviewTimelineItem(BaseModel):
    id: str
    kind: ReviewTimelineKind
    occurred_at: datetime
    actor_role: ReviewTimelineActor
    actor_id: int | None = None
    next_actor: ReviewTimelineNextActor | None = None
    submission_id: int
    snapshot_id: int | None = None
    case_id: int | None = None
    check_id: str | None = None
    source_id: int
    outcome: str | None = None
    finding_count: int | None = Field(None, ge=0)
    detail: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("occurred_at", mode="before")
    @classmethod
    def attach_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
