from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict

from app.i18n import tr


class Notification(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    type: str
    title: str
    content: Optional[str] = None
    target_url: Optional[str] = None
    is_read: bool
    created_at: datetime
    read_at: Optional[datetime] = None
    dismissed_at: Optional[datetime] = None

    @classmethod
    def localized(cls, value: object) -> "Notification":
        result = cls.model_validate(value)
        title_key = getattr(value, "title_key", None)
        content_key = getattr(value, "content_key", None)
        return result.model_copy(
            update={
                "title": tr(title_key, **(getattr(value, "title_params", None) or {}))
                if title_key
                else result.title,
                "content": tr(content_key, **(getattr(value, "content_params", None) or {}))
                if content_key
                else result.content,
            }
        )
