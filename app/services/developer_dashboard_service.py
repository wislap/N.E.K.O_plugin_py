from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin import Plugin, PluginStatus
from app.models.plugin_submission import PluginSubmission, SubmissionStatus
from app.models.user import User
from app.schemas.developer_dashboard import (
    DeveloperDashboard,
    DeveloperDashboardMetrics,
    DeveloperDashboardPlugin,
    PluginNotificationItem,
)
from app.schemas.plugin import LatestVersionPublic
from app.schemas.plugin_submission import ReviewProgressActor
from app.services.analytics_service import analytics_service
from app.services.plugin_projection import attach_latest_version
from app.services.submission_review_service import (
    SubmissionFilters,
    SubmissionReviewService,
)


class DeveloperDashboardService:
    """Build a bounded, author-facing overview without loading audit history."""

    def __init__(self) -> None:
        self.submissions = SubmissionReviewService()

    async def build(
        self,
        db: AsyncSession,
        *,
        user: User,
        preview_limit: int = 5,
        open_candidate_limit: int = 100,
    ) -> DeveloperDashboard:
        metrics = await self._metrics(db, author_id=user.id)
        
        # Get weekly statistics
        week_stats = await analytics_service.get_week_stats(db, author_id=user.id)
        
        # Get plugin notifications
        plugin_notifications = await analytics_service.get_plugin_notifications(
            db, author_id=user.id
        )
        
        draft_page = await self.submissions.list_submissions(
            db,
            filters=SubmissionFilters(status=SubmissionStatus.DRAFT),
            page=1,
            page_size=preview_limit,
            author_id=user.id,
        )
        open_result = await db.execute(
            select(PluginSubmission)
            .options(*self.submissions.load_options)
            .where(
                PluginSubmission.author_id == user.id,
                PluginSubmission.status.in_(
                    (SubmissionStatus.SUBMITTED, SubmissionStatus.IN_REVIEW)
                ),
            )
            .order_by(desc(PluginSubmission.updated_at), desc(PluginSubmission.id))
            .limit(open_candidate_limit + 1)
        )
        open_candidates = list(open_result.scalars().unique().all())
        open_overflow = len(open_candidates) > open_candidate_limit
        open_candidates = open_candidates[:open_candidate_limit]
        open_candidates = await self.submissions.enrich_submissions_with_progress(
            db,
            open_candidates,
        )
        author_actions = [
            submission
            for submission in open_candidates
            if getattr(submission, "review_progress", None) is not None
            and submission.review_progress.next_actor == ReviewProgressActor.AUTHOR
        ]
        actions = sorted(
            [*draft_page.items, *author_actions],
            key=lambda submission: submission.updated_at,
            reverse=True,
        )[:preview_limit]

        return DeveloperDashboard(
            metrics=DeveloperDashboardMetrics(
                published_plugins=metrics["published_plugins"],
                total_downloads=metrics["total_downloads"],
                total_likes=metrics["total_likes"],
                total_views=metrics["total_views"],
                week_views=week_stats["week_views"],
                week_comments=week_stats["week_comments"],
                week_issues=week_stats["week_issues"],
            ),
            action_total=draft_page.total + len(author_actions),
            action_total_capped=open_overflow,
            actions=actions,
            plugin_notifications=[
                PluginNotificationItem(**item) for item in plugin_notifications
            ],
        )

    @staticmethod
    async def _metrics(
        db: AsyncSession,
        *,
        author_id: int,
    ) -> dict:
        row = (
            await db.execute(
                select(
                    func.count(Plugin.id),
                    func.coalesce(func.sum(Plugin.download_count), 0),
                    func.coalesce(func.sum(Plugin.likes), 0),
                    func.coalesce(func.sum(Plugin.view_count), 0),
                ).where(
                    Plugin.author_id == author_id,
                    Plugin.status == PluginStatus.APPROVED,
                )
            )
        ).one()
        return {
            "published_plugins": int(row[0] or 0),
            "total_downloads": int(row[1] or 0),
            "total_likes": int(row[2] or 0),
            "total_views": int(row[3] or 0),
        }

    @staticmethod
    async def list_plugins(
        db: AsyncSession,
        *,
        author_id: int,
    ) -> list[DeveloperDashboardPlugin]:
        result = await db.execute(
            select(Plugin)
            .where(Plugin.author_id == author_id)
            .order_by(desc(Plugin.updated_at), desc(Plugin.id))
        )
        plugins = list(result.scalars().all())

        await attach_latest_version(db, plugins, channel="stable")
        stable_versions = {
            plugin.id: plugin.__dict__.get("latest_version")
            for plugin in plugins
        }
        await attach_latest_version(db, plugins, channel="beta")
        beta_versions = {
            plugin.id: plugin.__dict__.get("latest_version")
            for plugin in plugins
        }

        return [
            DeveloperDashboardPlugin(
                id=plugin.id,
                name=plugin.name,
                slug=plugin.slug,
                icon_url=plugin.icon_url,
                repo_url=plugin.repo_url,
                status=plugin.status,
                download_count=plugin.download_count,
                likes=plugin.likes,
                stable_version=(
                    LatestVersionPublic.model_validate(stable_versions[plugin.id])
                    if stable_versions[plugin.id] is not None
                    else None
                ),
                beta_version=(
                    LatestVersionPublic.model_validate(beta_versions[plugin.id])
                    if beta_versions[plugin.id] is not None
                    else None
                ),
            )
            for plugin in plugins
        ]


developer_dashboard_service = DeveloperDashboardService()
