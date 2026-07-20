import enum

from pydantic import BaseModel, Field

from app.schemas.plugin_submission import ReviewCounts
from app.schemas.review_evidence import ReviewEvidenceWaiver
from app.schemas.review_check import ReviewCheckRow


class ReviewApprovalStatus(str, enum.Enum):
    READY = "ready"
    WAITING = "waiting"
    BLOCKED = "blocked"
    ATTENTION = "attention"


class AutomatedCheckState(str, enum.Enum):
    NOT_STARTED = "not_started"
    QUEUED = "queued"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"


class AutomatedCheckSummary(BaseModel):
    state: AutomatedCheckState
    finding_count: int = 0
    evidence_run_id: int | None = None
    waiver: ReviewEvidenceWaiver | None = None
    waiver_eligible: bool = False


class ReviewGateIssue(BaseModel):
    code: str
    message: str
    count: int | None = None
    overrideable: bool = False


class ReviewApprovalGate(BaseModel):
    status: ReviewApprovalStatus
    can_approve: bool
    override_allowed: bool
    automated_check: AutomatedCheckSummary
    checks: list[ReviewCheckRow] = Field(default_factory=list)
    human_review: ReviewCounts = Field(default_factory=ReviewCounts)
    blockers: list[ReviewGateIssue] = Field(default_factory=list)
    warnings: list[ReviewGateIssue] = Field(default_factory=list)
