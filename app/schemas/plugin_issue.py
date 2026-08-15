from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.models.conversation import PluginIssueState
from app.schemas.conversation import ConversationActor, ConversationMessageRead


class PluginIssueCapabilities(BaseModel):
    can_reply: bool
    can_close: bool
    can_reopen: bool
    can_moderate: bool
    can_hide: bool
    can_unhide: bool


class PluginIssueCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=10_000)
    client_request_id: UUID

    @field_validator("title", "body")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("text must not be blank")
        return normalized


class PluginIssueSummary(BaseModel):
    id: int
    plugin_id: int
    title: str | None
    state: PluginIssueState
    is_hidden: bool
    author: ConversationActor
    message_count: int
    last_message_at: datetime
    created_at: datetime
    updated_at: datetime
    capabilities: PluginIssueCapabilities


class PluginIssueDetail(PluginIssueSummary):
    messages: list[ConversationMessageRead]
    next_message_cursor: int | None = None


class PluginIssueList(BaseModel):
    items: list[PluginIssueSummary]
    next_cursor: int | None = None
    can_create: bool
