import enum

from pydantic import BaseModel, ConfigDict, Field

from app.models.plugin_submission import ReviewCommentSeverity


class ReviewFindingComparison(str, enum.Enum):
    COMPARABLE = "comparable"
    FIRST_REVISION = "first_revision"
    BASELINE_UNAVAILABLE = "baseline_unavailable"
    CURRENT_UNAVAILABLE = "current_unavailable"


class ReviewFindingDiffItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tool: str
    rule_id: str | None
    severity: ReviewCommentSeverity
    target_path: str | None
    start_line: int | None
    end_line: int | None
    message: str


class ReviewFindingCheckDiff(BaseModel):
    check_id: str
    comparison: ReviewFindingComparison
    current_run_id: int | None = None
    previous_run_id: int | None = None
    config_changed: bool = False
    new_findings: list[ReviewFindingDiffItem] = Field(default_factory=list)
    persistent_findings: list[ReviewFindingDiffItem] = Field(default_factory=list)
    resolved_findings: list[ReviewFindingDiffItem] = Field(default_factory=list)
    current_findings: list[ReviewFindingDiffItem] = Field(default_factory=list)


class ReviewFindingDiff(BaseModel):
    submission_id: int
    current_snapshot_id: int
    current_revision_number: int
    previous_snapshot_id: int | None = None
    previous_revision_number: int | None = None
    checks: list[ReviewFindingCheckDiff] = Field(default_factory=list)
