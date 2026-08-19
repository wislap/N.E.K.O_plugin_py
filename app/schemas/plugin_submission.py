from app.i18n import tr
import enum
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.models.plugin_submission import (
    ReviewCaseStatus,
    ReviewCommentSeverity,
    ReviewDecision,
    ReviewEventType,
    ReviewTargetArea,
    SubmissionStatus,
)
from app.schemas.common import PaginatedResponse
from app.schemas.review_check import ReviewCheckConclusion, ReviewCheckExecutionState
from app.utils.plugin_validator import validate_github_repository_icon_url


MAX_SUBMISSION_DESCRIPTION_CHARS = 20_000
MAX_SUBMISSION_TAGS = 32
MAX_SUBMISSION_TAG_CHARS = 50
MAX_SUBMISSION_TAG_TOTAL_CHARS = 1_000
MAX_SUBMISSION_CONTENT_TOTAL_CHARS = 80_000
MAX_SUBMISSION_METADATA_DEPTH = 8
MAX_SUBMISSION_METADATA_NODES = 1_000
MAX_SUBMISSION_METADATA_BYTES = 65_536


@dataclass(frozen=True)
class SubmissionContent:
    description: str | None
    tags: list[str] | None
    metadata: dict[str, Any] | None


def submission_content_total_chars(content: SubmissionContent) -> int:
    metadata_json = json.dumps(
        content.metadata or {},
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
    return (
        len(content.description or "")
        + sum(len(tag) for tag in content.tags or [])
        + len(metadata_json)
    )


def validate_submission_content_total(content: SubmissionContent) -> None:
    if submission_content_total_chars(content) > MAX_SUBMISSION_CONTENT_TOTAL_CHARS:
        raise ValueError(
            tr('api.auto.plugin_submission.theTotalNumberOfCharactersForDescriptionTags', value1=MAX_SUBMISSION_CONTENT_TOTAL_CHARS)
        )


def _as_explicit_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class UtcSubmissionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @field_serializer(
        "created_at",
        "updated_at",
        "submitted_at",
        "closed_at",
        "opened_at",
        "resolved_at",
        "last_meaningful_at",
        "last_message_at",
        "started_at",
        "ended_at",
        check_fields=False,
    )
    def serialize_datetime_as_utc(self, value: datetime | None):
        return _as_explicit_utc(value)


class StrictSubmissionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_content_total(self):
        validate_submission_content_total(
            SubmissionContent(
                description=getattr(self, "description", None),
                tags=getattr(self, "tags", None),
                metadata=getattr(self, "metadata", None),
            )
        )
        return self

    @field_validator("tags", check_fields=False)
    @classmethod
    def validate_tags(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if len(value) > MAX_SUBMISSION_TAGS:
            raise ValueError(tr('api.auto.plugin_submission.tagsCannotExceedValueItems', value1=MAX_SUBMISSION_TAGS))
        if any(not tag.strip() for tag in value):
            raise ValueError(tr('api.auto.plugin_submission.tagsCannotContainEmptyTags'))
        if any(len(tag) > MAX_SUBMISSION_TAG_CHARS for tag in value):
            raise ValueError(
                tr('api.auto.plugin_submission.aSingleTagCannotExceedValueCharacters', value1=MAX_SUBMISSION_TAG_CHARS)
            )
        if sum(len(tag) for tag in value) > MAX_SUBMISSION_TAG_TOTAL_CHARS:
            raise ValueError(
                tr('api.auto.plugin_submission.theTotalNumberOfCharactersInTagsCannot', value1=MAX_SUBMISSION_TAG_TOTAL_CHARS)
            )
        return value

    @field_validator("metadata", check_fields=False)
    @classmethod
    def validate_metadata(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None

        nodes = 0
        stack: list[tuple[Any, int]] = [(value, 1)]
        while stack:
            node, depth = stack.pop()
            nodes += 1
            if nodes > MAX_SUBMISSION_METADATA_NODES:
                raise ValueError(
                    tr('api.auto.plugin_submission.metadataCannotExceedValueNodes', value1=MAX_SUBMISSION_METADATA_NODES)
                )
            if depth > MAX_SUBMISSION_METADATA_DEPTH:
                raise ValueError(
                    tr('api.auto.plugin_submission.metadataNestingCannotExceedValueLevels', value1=MAX_SUBMISSION_METADATA_DEPTH)
                )
            if isinstance(node, dict):
                stack.extend((item, depth + 1) for item in node.values())
            elif isinstance(node, list):
                stack.extend((item, depth + 1) for item in node)

        encoded = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded) > MAX_SUBMISSION_METADATA_BYTES:
            raise ValueError(
                tr('api.auto.plugin_submission.metadataCannotExceedValueBytesAfterEncoding', value1=MAX_SUBMISSION_METADATA_BYTES)
            )
        return value


class SubmissionDraftCreate(StrictSubmissionWrite):
    repo_url: str = Field(..., min_length=1, max_length=500)
    plugin_name: str = Field(..., min_length=1, max_length=100)
    plugin_slug: str = Field(..., min_length=1, max_length=100)
    description: str | None = Field(None, max_length=MAX_SUBMISSION_DESCRIPTION_CHARS)
    short_description: str | None = Field(None, max_length=255)
    icon_url: str | None = Field(None, max_length=500)
    zone_slug: str | None = Field(None, max_length=50)
    tags: list[str] = Field(default_factory=list)
    submitted_ref: str | None = Field(None, max_length=120)
    resolved_commit: str | None = Field(None, max_length=64)
    commit_url: str | None = Field(None, max_length=500)
    license_name: str | None = Field(None, max_length=100)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_icon_url(self):
        if self.icon_url:
            validate_github_repository_icon_url(self.icon_url, self.repo_url)
        return self


class RepositoryPreviewRequest(StrictSubmissionWrite):
    repo_url: str = Field(..., min_length=1, max_length=500)
    submitted_ref: str | None = Field(None, max_length=120)


class RepositoryPreview(BaseModel):
    resolved_commit: str
    submitted_ref: str
    commit_url: str
    plugin_id: str | None = None
    plugin_name: str | None = None
    description: str | None = None
    short_description: str | None = None
    license_name: str | None = None
    workflow_status: Literal["available", "missing", "disabled", "unknown"]
    warnings: list[str] = Field(default_factory=list)


class SubmissionDraftUpdate(StrictSubmissionWrite):
    repo_url: str | None = Field(None, min_length=1, max_length=500)
    plugin_name: str | None = Field(None, min_length=1, max_length=100)
    plugin_slug: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=MAX_SUBMISSION_DESCRIPTION_CHARS)
    short_description: str | None = Field(None, max_length=255)
    icon_url: str | None = Field(None, max_length=500)
    zone_slug: str | None = Field(None, max_length=50)
    tags: list[str] | None = None
    submitted_ref: str | None = Field(None, max_length=120)
    resolved_commit: str | None = Field(None, max_length=64)
    commit_url: str | None = Field(None, max_length=500)
    license_name: str | None = Field(None, max_length=100)
    metadata: dict[str, Any] | None = None


class SubmissionRevisionCreate(SubmissionDraftUpdate):
    base_snapshot_id: int = Field(..., gt=0)
    note: str = Field(..., min_length=1, max_length=1000)

    @field_validator("note")
    @classmethod
    def validate_note(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError(tr('api.auto.plugin_submission.repairDescriptionCannotBeEmpty'))
        return stripped


class SubmitRequest(StrictSubmissionWrite):
    note: str | None = Field(None, max_length=1000)


class ReviewStartRequest(StrictSubmissionWrite):
    note: str | None = Field(None, max_length=1000)


class ReviewDecisionRequest(StrictSubmissionWrite):
    summary: str | None = Field(None, max_length=4000)
    force: bool = False


def _validate_review_target_ref(value: str | None) -> str | None:
    if value is None:
        return None
    target_ref = value.strip()
    if not target_ref:
        return None
    if any(ord(character) < 32 for character in target_ref):
        raise ValueError(tr('api.auto.plugin_submission.targetRefCannotContainControlCharacters'))
    if target_ref.startswith(("/", "\\")) or "\\" in target_ref:
        raise ValueError(tr('api.auto.plugin_submission.targetRefMustBeARepositoryRelativePath'))

    scheme_match = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", target_ref)
    if scheme_match:
        scheme = scheme_match.group(1).casefold()
        line_reference = re.fullmatch(
            r"(?=[^:]*[./])(?:[^/\\:]+/)*[^/\\:]+:\d+(?::\d+)?",
            target_ref,
        )
        if line_reference:
            return target_ref
        if scheme != "https":
            raise ValueError(tr('api.auto.plugin_submission.targetRefDoesNotAllowActiveContentOr'))
        try:
            parsed = urlsplit(target_ref)
            port = parsed.port
        except ValueError as error:
            raise ValueError(tr('api.auto.plugin_submission.targetRefGithubUrlIsInvalid')) from error
        if (parsed.hostname or "").casefold() != "github.com":
            raise ValueError(tr('api.auto.plugin_submission.targetRefUrlOnlyAllowedGithubCom'))
        if parsed.username or parsed.password or port is not None:
            raise ValueError(tr('api.auto.plugin_submission.targetRefGithubUrlCannotContainCredentialsOr'))
        path_parts = [part for part in parsed.path.split("/") if part]
        if len(path_parts) < 2 or ".." in path_parts:
            raise ValueError(tr('api.auto.plugin_submission.targetRefGithubUrlMustPointToThe'))
        return target_ref

    path = target_ref.split("#", 1)[0]
    if any(part == ".." for part in path.split("/")):
        raise ValueError(tr('api.auto.plugin_submission.targetRefCannotJumpOutOfTheWarehouse'))
    return target_ref


class _ReviewTargetRefInput(StrictSubmissionWrite):
    target_ref: str | None = Field(None, max_length=500)

    @field_validator("target_ref")
    @classmethod
    def validate_target_ref(cls, value: str | None) -> str | None:
        return _validate_review_target_ref(value)


class ReviewCommentCreate(_ReviewTargetRefInput):
    severity: ReviewCommentSeverity
    target_area: ReviewTargetArea
    body: str = Field(..., min_length=1, max_length=8000)


class ReviewCommentUpdate(_ReviewTargetRefInput):
    severity: ReviewCommentSeverity | None = None
    target_area: ReviewTargetArea | None = None
    body: str | None = Field(None, min_length=1, max_length=8000)


class SubmissionSnapshot(UtcSubmissionResponse):

    id: int
    submission_id: int
    revision_number: int
    repo_url: str
    repo_owner: str | None
    repo_name: str | None
    submitted_ref: str | None
    resolved_commit: str | None
    commit_url: str | None
    actions_run_url: str | None
    artifact_url: str | None
    license_name: str | None
    plugin_name: str
    plugin_slug: str
    description: str | None
    short_description: str | None
    icon_url: str | None
    zone_slug: str | None
    tags: list[str]
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="snapshot_metadata")
    created_at: datetime


class ReviewFindingThreadSummary(UtcSubmissionResponse):
    """Conversation summary for one review finding.

    Shared by the reviewer read model (``ReviewComment``) and the author read
    model (``SubmissionWorkspaceFeedbackItem``) so both sides see the same
    shape. ``message_count`` mirrors ``Conversation.message_count``; it is never
    recounted from ``conversation_messages``. A finding without a conversation
    carries no summary at all (``thread`` is ``None``), because the link row is
    created lazily on the first message.
    """

    conversation_id: int
    message_count: int = Field(ge=0)
    last_message_at: datetime | None = None
    can_reply: bool


class ReviewComment(UtcSubmissionResponse):

    id: int
    case_id: int
    author_id: int
    severity: ReviewCommentSeverity
    target_area: ReviewTargetArea
    target_ref: str | None
    body: str
    is_resolved: bool
    resolved_by: int | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime
    thread: ReviewFindingThreadSummary | None = None


class ReviewEvent(UtcSubmissionResponse):

    id: int
    submission_id: int
    case_id: int | None
    actor_id: int | None
    event_type: ReviewEventType
    payload: dict[str, Any]
    created_at: datetime


class ReviewCase(UtcSubmissionResponse):

    id: int
    submission_id: int
    snapshot_id: int
    status: ReviewCaseStatus
    decision: ReviewDecision | None
    opened_by: int | None
    closed_by: int | None
    decision_summary: str | None
    opened_at: datetime
    closed_at: datetime | None
    comments: list[ReviewComment] = Field(default_factory=list)


class ReviewCounts(BaseModel):
    critical: int = 0
    major: int = 0
    minor: int = 0
    nitpick: int = 0
    unresolved: int = 0


class ReviewProgressAutomatedCheck(BaseModel):
    execution_state: ReviewCheckExecutionState
    conclusion: ReviewCheckConclusion | None = None
    finding_count: int = 0


class ReviewProgressPhase(str, enum.Enum):
    CHECKING = "checking"
    AUTHOR_ACTION = "author_action"
    SYSTEM_ATTENTION = "system_attention"
    AWAITING_HUMAN = "awaiting_human"
    DEGRADED_REVIEW = "degraded_review"
    HUMAN_REVIEW = "human_review"
    CLOSED = "closed"


class ReviewProgressActor(str, enum.Enum):
    SYSTEM = "system"
    AUTHOR = "author"
    REVIEWER = "reviewer"
    NONE = "none"


class ReviewResponsibility(str, enum.Enum):
    REVIEWER = "reviewer"
    AUTHOR = "author"
    SYSTEM = "system"


class ReviewProgress(BaseModel):
    phase: ReviewProgressPhase
    next_actor: ReviewProgressActor
    title: str
    description: str
    diagnostic_code: str | None = None
    automated_check: ReviewProgressAutomatedCheck | None = None


class ReviewTerminalKind(str, enum.Enum):
    APPROVED = "approved"
    REJECTED = "rejected"
    AUTHOR_WITHDRAWN = "author_withdrawn"
    REVIEWER_CLOSED = "reviewer_closed"
    SUPERSEDED = "superseded"
    UNKNOWN = "unknown"


class PluginSubmission(UtcSubmissionResponse):

    id: int
    plugin_id: int | None
    author_id: int
    status: SubmissionStatus
    decision: ReviewDecision | None
    current_snapshot_id: int | None
    current_review_case_id: int | None
    created_at: datetime
    updated_at: datetime
    submitted_at: datetime | None
    closed_at: datetime | None
    current_snapshot: SubmissionSnapshot | None = None
    current_review_case: ReviewCase | None = None
    review_counts: ReviewCounts = Field(default_factory=ReviewCounts)
    author_name: str | None = None
    review_progress: ReviewProgress | None = None
    terminal_kind: ReviewTerminalKind | None = None


class ReviewSubmissionFacets(BaseModel):
    reviewer: int = 0
    author: int = 0
    system: int = 0
    approved: int = 0
    rejected: int = 0
    author_withdrawn: int = 0
    reviewer_closed: int = 0
    superseded: int = 0
    unknown: int = 0


class ReviewSubmissionPage(PaginatedResponse[PluginSubmission]):
    facets: ReviewSubmissionFacets = Field(default_factory=ReviewSubmissionFacets)


class PluginSubmissionDetail(PluginSubmission):
    snapshots: list[SubmissionSnapshot] = Field(default_factory=list)
    review_cases: list[ReviewCase] = Field(default_factory=list)
    events: list[ReviewEvent] = Field(default_factory=list)


class ReviewOverview(BaseModel):
    draft: int = 0
    submitted: int = 0
    in_review: int = 0
    closed: int = 0
    approved: int = 0
    rejected: int = 0
    unresolved_critical: int = 0
    unresolved_major: int = 0
