from __future__ import annotations

from datetime import datetime

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.time import utc_now
from app.models.plugin import Plugin, PluginStatus
from app.models.plugin_submission import PluginSubmission, ReviewDecision, SubmissionStatus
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


def attention_cards(creator: AccountSummaryCreator) -> list[AccountSummaryAction]:
    cards: list[AccountSummaryAction] = []
    if creator.rejected_submissions > 0:
        cards.append(
            AccountSummaryAction(
                id="market-submissions-rejected",
                title="插件申请需要修改",
                description=f"{creator.rejected_submissions} 个申请被退回，建议优先处理。",
                tone="danger",
                action_label="查看申请",
                action_href=market_href("/my/plugins"),
            )
        )
    if creator.draft_submissions > 0:
        cards.append(
            AccountSummaryAction(
                id="market-submissions-draft",
                title="草稿还未提交",
                description=f"{creator.draft_submissions} 个插件草稿可以继续完善。",
                tone="warning",
                action_label="继续编辑",
                action_href=market_href("/my/plugins"),
            )
        )
    if creator.pending_submissions > 0:
        cards.append(
            AccountSummaryAction(
                id="market-submissions-pending",
                title="插件正在审核",
                description=f"{creator.pending_submissions} 个申请等待审核结果。",
                tone="info",
                action_label="查看进度",
                action_href=market_href("/my/plugins"),
            )
        )
    return cards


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
        "draft": 0,
        "pending": 0,
        "rejected": 0,
    }
    submission_rows = await db.execute(
        select(PluginSubmission.status, PluginSubmission.decision, func.count(PluginSubmission.id))
        .where(PluginSubmission.author_id == user.id)
        .group_by(PluginSubmission.status, PluginSubmission.decision)
    )
    for submission_status, decision, count in submission_rows.all():
        if submission_status == SubmissionStatus.DRAFT:
            submission_counts["draft"] += count
        elif submission_status in {SubmissionStatus.SUBMITTED, SubmissionStatus.IN_REVIEW}:
            submission_counts["pending"] += count
        elif decision == ReviewDecision.REJECTED:
            submission_counts["rejected"] += count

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
        draft_submissions=int(submission_counts["draft"]),
        pending_submissions=int(submission_counts["pending"]),
        rejected_submissions=int(submission_counts["rejected"]),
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
        attention=attention_cards(creator),
    )
