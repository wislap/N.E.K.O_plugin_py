"""Auth Domain authorization projection schemas."""

from pydantic import BaseModel


class UserPermissionsResponse(BaseModel):
    user_id: int
    username: str
    permissions: list[str]
