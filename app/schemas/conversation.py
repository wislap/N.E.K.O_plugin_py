from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ConversationActor(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    display_name: str | None
    avatar_url: str | None


class ReplyPreview(BaseModel):
    id: int
    author: ConversationActor
    body: str | None
    is_hidden: bool


class ConversationMessageRead(BaseModel):
    id: int
    author: ConversationActor
    reply_to: ReplyPreview | None
    body: str | None
    format: Literal["plain"] = "plain"
    is_hidden: bool
    created_at: datetime
    can_hide: bool
    can_unhide: bool


class ConversationMessageCreate(BaseModel):
    body: str = Field(min_length=1, max_length=10_000)
    reply_to_id: int | None = Field(None, ge=1)
    client_message_id: UUID

    @field_validator("body")
    @classmethod
    def reject_blank_body(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("text must not be blank")
        return normalized


class ConversationMessageList(BaseModel):
    items: list[ConversationMessageRead]
    next_cursor: int | None = None


class ConversationThreadRead(BaseModel):
    messages: list[ConversationMessageRead]
    next_cursor: int | None = None
    can_reply: bool
    can_moderate: bool


class MessageHideRequest(BaseModel):
    reason: str | None = Field(None, max_length=500)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None
