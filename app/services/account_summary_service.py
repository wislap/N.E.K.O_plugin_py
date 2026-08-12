from __future__ import annotations
from app.i18n import tr

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.time import utc_now
from app.models.plugin import Plugin, PluginStatus
from app.models.plugin_submission import (
    PluginReviewEvent,
    PluginSubmission,
    ReviewDecision,
    ReviewEventType,
    SubmissionStatus,
)
from app.models.user import User
from app.models.user_plugin_install import UserPluginInstall
from app.schemas.account_summary import (
    AccountSummary,
    AccountSummaryAction,
    AccountSummaryCreator,
    AccountSummaryLibrary,
    AccountSummaryMarketUser,
    AccountSummaryPluginPreview,
)


def market_href(path: str) -> str:
    base = settings.FRONTEND_BASE_URL.rstrip("/")
    route = path if path.startswith("/") else f"/{path}"
    return f"{base}/#{route}"


def member_days(created_at: datetime | None) -> int:
    if created_at is None:
        return 1
    return max(1, (utc_now().date() - created_at.date()).days + 1)


@dataclass(frozen=True)
class AttentionOccurrence:
    occurred_at: datetime
    occurrence_key: str


@dataclass(frozen=True)
class AttentionDefinition:
    action_id: str
    title_key: str
    description_key: str
    tone: Literal["info", "warning", "danger"]
    action_label_key: str
    statuses: frozenset[SubmissionStatus]
    event_types: frozenset[ReviewEventType]
    fallback_fields: tuple[str, ...]
    decision: ReviewDecision | None = None

    def matches(
        self,
        status: SubmissionStatus,
        decision: ReviewDecision | None,
    ) -> bool:
        return status in self.statuses and (
            self.decision is None or decision == self.decision
        )


def submission_matches(definition: AttentionDefinition):
    predicate = PluginSubmission.status.in_(definition.statuses)
    if definition.decision is not None:
        predicate = (
            predicate
            & (PluginSubmission.decision == definition.decision)
        )
    return predicate


ATTENTION_DEFINITIONS = (
    AttentionDefinition(
        action_id="market-submissions-rejected",
        title_key='api.auto.account_summary_service.plugInApplicationNeedsToBeModified',
        description_key='api.auto.account_summary_service.valueApplicationsWereReturnedItIsRecommendedTo',
        tone="danger",
        action_label_key='api.auto.account_summary_service.viewApplication',
        statuses=frozenset({SubmissionStatus.CLOSED}),
        event_types=frozenset({ReviewEventType.REJECTED}),
        fallback_fields=("closed_at", "updated_at", "created_at"),
        decision=ReviewDecision.REJECTED,
    ),
    AttentionDefinition(
        action_id="market-submissions-draft",
        title_key='api.auto.account_summary_service.theDraftHasNotBeenSubmittedYet',
        description_key='api.auto.account_summary_service.valuePluginDraftsAreReadyForFurtherDevelopment',
        tone="warning",
        action_label_key='api.auto.account_summary_service.continueEditing',
        statuses=frozenset({SubmissionStatus.DRAFT}),
        event_types=frozenset(
            {ReviewEventType.DRAFT_CREATED, ReviewEventType.DRAFT_UPDATED}
        ),
        fallback_fields=("updated_at", "created_at"),
    ),
    AttentionDefinition(
        action_id="market-submissions-pending",
        title_key='api.auto.account_summary_service.pluginIsUnderReview',
        description_key='api.auto.account_summary_service.valueApplicationsAreAwaitingReview',
        tone="info",
        action_label_key='api.auto.account_summary_service.viewProgress',
        statuses=frozenset(
            {SubmissionStatus.SUBMITTED, SubmissionStatus.IN_REVIEW}
        ),
        event_types=frozenset(
            {
                ReviewEventType.SUBMITTED,
                ReviewEventType.REVIEW_STARTED,
                ReviewEventType.REOPENED,
                ReviewEventType.DRAFT_UPDATED,
            }
        ),
        fallback_fields=("submitted_at", "updated_at", "created_at"),
    ),
)


def attention_cards(
    counts: dict[str, int],
    occurrences: dict[str, AttentionOccurrence],
) -> list[AccountSummaryAction]:
    cards: list[AccountSummaryAction] = []
    for definition in ATTENTION_DEFINITIONS:
        count = counts[definition.action_id]
        if count <= 0:
            continue
        occurrence = occurrences[definition.action_id]
        cards.append(
            AccountSummaryAction(
                id=definition.action_id,
                title=tr(definition.title_key),
                description=tr(definition.description_key, count=count),
                tone=definition.tone,
                action_label=tr(definition.action_label_key),
                action_href=market_href("/my/plugins"),
                occurred_at=occurrence.occurred_at,
                occurrence_key=occurrence.occurrence_key,
            )
        )
    return cards


async def latest_attention_event(
    db: AsyncSession,
    *,
    user_id: int,
    definition: AttentionDefinition,
) -> tuple[int, datetime] | None:
    statement = (
        select(PluginReviewEvent.id, PluginReviewEvent.created_at)
        .join(PluginSubmission, PluginSubmission.id == PluginReviewEvent.submission_id)
        .where(PluginSubmission.author_id == user_id)
        .where(submission_matches(definition))
        .where(PluginReviewEvent.event_type.in_(definition.event_types))
    )
    result = await db.execute(
        statement.order_by(
            PluginReviewEvent.created_at.desc(),
            PluginReviewEvent.id.desc(),
        ).limit(1)
    )
    row = result.one_or_none()
    return (int(row.id), row.created_at) if row else None


async def attention_membership_digest(
    db: AsyncSession,
    *,
    user_id: int,
    definition: AttentionDefinition,
) -> str:
    statement = (
        select(PluginSubmission.id)
        .where(PluginSubmission.author_id == user_id)
        .where(submission_matches(definition))
        .order_by(PluginSubmission.id)
        .execution_options(yield_per=128)
    )
    digest = hashlib.sha256()
    result = await db.stream_scalars(statement)
    async for submission_id in result:
        digest.update(str(submission_id).encode())
        digest.update(b",")
    return digest.hexdigest()[:16]


async def build_attention_occurrences(
    db: AsyncSession,
    *,
    user_id: int,
    counts: dict[str, int],
    fallback_times: dict[str, datetime],
) -> dict[str, AttentionOccurrence]:
    occurrences: dict[str, AttentionOccurrence] = {}
    for definition in ATTENTION_DEFINITIONS:
        action_id = definition.action_id
        count = counts[action_id]
        if count <= 0:
            continue
        latest_event = await latest_attention_event(
            db,
            user_id=user_id,
            definition=definition,
        )
        if latest_event:
            event_id, occurred_at = latest_event
            revision = f"event-{event_id}"
        else:
            occurred_at = fallback_times[action_id]
            revision = f"time-{occurred_at.isoformat()}"
        membership_digest = await attention_membership_digest(
            db,
            user_id=user_id,
            definition=definition,
        )
        occurrences[action_id] = AttentionOccurrence(
            occurred_at=occurred_at,
            occurrence_key=(
                f"{action_id}:{count}:{revision}:members-{membership_digest}"
            ),
        )
    return occurrences


async def get_user_by_ory_subject(db: AsyncSession, ory_subject: str) -> User | None:
    result = await db.execute(
        select(User)
        .where(User.ory_subject == ory_subject)
        .where(User.deleted_at.is_(None))
    )
    return result.scalar_one_or_none()


async def build_account_summary(db: AsyncSession, user: User) -> AccountSummary:
    plugin_stats_result = await db.execute(
        select(
            func.count(Plugin.id),
            func.coalesce(func.sum(Plugin.download_count), 0),
            func.coalesce(func.sum(Plugin.likes), 0),
        )
        .where(Plugin.author_id == user.id)
        .where(Plugin.status == PluginStatus.APPROVED)
    )
    published_plugins, total_downloads, total_likes = plugin_stats_result.one()

    latest_plugin_result = await db.execute(
        select(Plugin)
        .where(Plugin.author_id == user.id)
        .where(Plugin.status == PluginStatus.APPROVED)
        .order_by(desc(func.coalesce(Plugin.published_at, Plugin.created_at)))
        .limit(1)
    )
    latest_plugin = latest_plugin_result.scalar_one_or_none()

    submission_counts = {
        definition.action_id: 0 for definition in ATTENTION_DEFINITIONS
    }
    submission_rows = await db.execute(
        select(
            PluginSubmission.status,
            PluginSubmission.decision,
            func.count(PluginSubmission.id),
            func.max(PluginSubmission.created_at),
            func.max(PluginSubmission.updated_at),
            func.max(PluginSubmission.submitted_at),
            func.max(PluginSubmission.closed_at),
        )
        .where(PluginSubmission.author_id == user.id)
        .group_by(PluginSubmission.status, PluginSubmission.decision)
    )
    fallback_times: dict[str, datetime] = {}
    for (
        submission_status,
        decision,
        count,
        latest_created_at,
        latest_updated_at,
        latest_submitted_at,
        latest_closed_at,
    ) in submission_rows.all():
        definition = next(
            (
                candidate
                for candidate in ATTENTION_DEFINITIONS
                if candidate.matches(submission_status, decision)
            ),
            None,
        )
        if definition is None:
            continue
        timestamps = {
            "created_at": latest_created_at,
            "updated_at": latest_updated_at,
            "submitted_at": latest_submitted_at,
            "closed_at": latest_closed_at,
        }
        submission_counts[definition.action_id] += int(count)
        fallback_times[definition.action_id] = max_datetime(
            fallback_times.get(definition.action_id),
            *(timestamps[field] for field in definition.fallback_fields),
        )

    install_stats_result = await db.execute(
        select(
            func.count(UserPluginInstall.id),
            func.max(UserPluginInstall.last_seen_at),
        ).where(UserPluginInstall.user_id == user.id)
    )
    installed_plugins, last_seen_at = install_stats_result.one()

    creator = AccountSummaryCreator(
        published_plugins=int(published_plugins or 0),
        total_downloads=int(total_downloads or 0),
        total_likes=int(total_likes or 0),
        draft_submissions=submission_counts["market-submissions-draft"],
        pending_submissions=submission_counts["market-submissions-pending"],
        rejected_submissions=submission_counts["market-submissions-rejected"],
        latest_plugin=AccountSummaryPluginPreview(
            id=latest_plugin.id,
            name=latest_plugin.name,
            slug=latest_plugin.slug,
            icon_url=latest_plugin.icon_url,
            published_at=latest_plugin.published_at,
        )
        if latest_plugin
        else None,
    )
    occurrences = await build_attention_occurrences(
        db,
        user_id=user.id,
        counts=submission_counts,
        fallback_times=fallback_times,
    )

    return AccountSummary(
        market_user=AccountSummaryMarketUser(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            avatar_url=user.avatar_url,
            created_at=user.created_at,
            member_days=member_days(user.created_at),
        ),
        creator=creator,
        library=AccountSummaryLibrary(
            installed_plugins=int(installed_plugins or 0),
            last_seen_at=last_seen_at,
        ),
        attention=attention_cards(submission_counts, occurrences),
    )


def max_datetime(*values: datetime | None) -> datetime:
    present = [value for value in values if value is not None]
    if not present:
        raise RuntimeError("Attention submissions must have a persisted timestamp.")
    return max(present)
