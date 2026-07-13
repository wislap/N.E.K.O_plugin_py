"""Auth Domain authorization projection schemas."""

from pydantic import BaseModel, Field


class UserPermissionsResponse(BaseModel):
    user_id: int
    username: str
    is_admin: bool = False
    is_super_admin: bool = False
    level: int = 0
    permissions: list[str]
    groups: list[str]
    roles: list[dict] = Field(default_factory=list)
