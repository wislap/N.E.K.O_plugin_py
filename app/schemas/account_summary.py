from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class AccountSummaryAction(BaseModel):
    id: str
    title: str
    description: str
    tone: Literal["info", "warning", "danger"] = "info"
    action_label: str
    action_href: str
    occurred_at: datetime
    occurrence_key: str
    dismissible: bool = True


class AccountSummaryMarketUser(BaseModel):
    id: int
    username: str
    display_name: str | None = None
    avatar_url: str | None = None
    created_at: datetime
    member_days: int


class AccountSummaryPluginPreview(BaseModel):
    id: int
    name: str
    slug: str
    icon_url: str | None = None
    published_at: datetime | None = None


class AccountSummaryCreator(BaseModel):
    published_plugins: int = 0
    total_downloads: int = 0
    total_likes: int = 0
    draft_submissions: int = 0
    pending_submissions: int = 0
    rejected_submissions: int = 0
    latest_plugin: AccountSummaryPluginPreview | None = None


class AccountSummaryLibrary(BaseModel):
    installed_plugins: int = 0
    last_seen_at: datetime | None = None


class AccountSummary(BaseModel):
    market_user: AccountSummaryMarketUser
    creator: AccountSummaryCreator
    library: AccountSummaryLibrary
    attention: list[AccountSummaryAction] = []
