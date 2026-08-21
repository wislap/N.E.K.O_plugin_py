from pydantic import BaseModel, ConfigDict

from app.models.plugin import PluginStatus
from app.schemas.plugin import LatestVersionPublic
from app.schemas.plugin_submission import PluginSubmission


class DeveloperDashboardMetrics(BaseModel):
    published_plugins: int = 0
    total_downloads: int = 0
    total_likes: int = 0
    total_views: int = 0
    week_views: int = 0
    week_comments: int = 0
    week_issues: int = 0


class DeveloperDashboardPlugin(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    icon_url: str | None = None
    repo_url: str | None = None
    status: PluginStatus
    download_count: int = 0
    likes: int = 0
    stable_version: LatestVersionPublic | None = None
    beta_version: LatestVersionPublic | None = None


class PluginNotificationItem(BaseModel):
    plugin_id: int
    plugin_name: str
    plugin_slug: str
    new_comments: int
    new_issues: int


class DeveloperDashboard(BaseModel):
    metrics: DeveloperDashboardMetrics
    action_total: int = 0
    action_total_capped: bool = False
    actions: list[PluginSubmission]
    plugin_notifications: list[PluginNotificationItem] = []
