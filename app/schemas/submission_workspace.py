import enum
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.plugin_submission import (
    ReviewCaseStatus,
    ReviewCommentSeverity,
    ReviewDecision,
    ReviewTargetArea,
)
from app.schemas.plugin_submission import (
    PluginSubmission,
    ReviewFindingThreadSummary,
    SubmissionSnapshot,
    UtcSubmissionResponse,
)
from app.schemas.review_finding_diff import ReviewFindingDiff
from app.schemas.review_timeline import (
    ReviewTimelineActor,
    ReviewTimelineItem,
    ReviewTimelineKind,
)
from app.schemas.submission_review_visibility import (
    AuthorReviewCheckMatrix,
    AuthorReviewEvidenceCollection,
)


class SubmissionWorkspaceOverview(UtcSubmissionResponse):
    action_required: bool
    action_count: int = Field(ge=0)
    automatic_action_count: int = Field(ge=0)
    current_feedback_action_count: int = Field(ge=0)
    automatic_attention_count: int = Field(ge=0)
    unresolved_feedback_count: int = Field(ge=0)
    current_revision: int = Field(ge=1)
    next_actor: str
    last_meaningful_at: datetime | None = None


class SubmissionWorkspaceAutomatedReview(BaseModel):
    matrix: AuthorReviewCheckMatrix | None = None
    evidence: AuthorReviewEvidenceCollection | None = None
    finding_diff: ReviewFindingDiff | None = None


class SubmissionWorkspaceFeedbackDisposition(str, enum.Enum):
    CURRENT_ACTION = "current_action"
    AWAITING_RECHECK = "awaiting_recheck"
    RESOLVED = "resolved"
    HISTORICAL = "historical"


class SubmissionWorkspaceFeedbackItem(UtcSubmissionResponse):
    id: int
    case_id: int
    snapshot_id: int
    revision_number: int
    severity: ReviewCommentSeverity
    target_area: ReviewTargetArea
    target_ref: str | None = None
    body: str
    is_resolved: bool
    disposition: SubmissionWorkspaceFeedbackDisposition
    actionable: bool
    superseded_by_revision: int | None = None
    created_at: datetime
    updated_at: datetime
    thread: ReviewFindingThreadSummary | None = None


class SubmissionWorkspaceRevision(BaseModel):
    snapshot: SubmissionSnapshot
    review_status: ReviewCaseStatus | None = None
    decision: ReviewDecision | None = None
    decision_summary: str | None = None
    unresolved_feedback_count: int = Field(default=0, ge=0)


class SubmissionWorkspaceActivityImportance(str, enum.Enum):
    IMPORTANT = "important"
    TECHNICAL = "technical"


class SubmissionWorkspaceActivityGroup(UtcSubmissionResponse):
    id: str
    importance: SubmissionWorkspaceActivityImportance
    kind: ReviewTimelineKind
    actor_role: ReviewTimelineActor
    started_at: datetime
    ended_at: datetime
    raw_count: int = Field(ge=1)
    items: list[ReviewTimelineItem] = Field(default_factory=list)


class SubmissionWorkspaceActivity(BaseModel):
    raw_count: int = Field(ge=0)
    total_raw_count: int = Field(ge=0)
    has_more: bool = False
    next_cursor: str | None = None
    groups: list[SubmissionWorkspaceActivityGroup] = Field(default_factory=list)


class SubmissionWorkspace(BaseModel):
    submission: PluginSubmission
    overview: SubmissionWorkspaceOverview
    automated_review: SubmissionWorkspaceAutomatedReview
    feedback: list[SubmissionWorkspaceFeedbackItem] = Field(default_factory=list)
    revisions: list[SubmissionWorkspaceRevision] = Field(default_factory=list)
    activity: SubmissionWorkspaceActivity
