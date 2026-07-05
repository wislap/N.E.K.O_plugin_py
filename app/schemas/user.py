from pydantic import BaseModel, ConfigDict, Field, EmailStr
from typing import List, Optional
from datetime import datetime

from app.schemas.account_summary import AccountSummary


class UserBase(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    email: EmailStr
    display_name: Optional[str] = Field(None, max_length=100)


class UserCreate(UserBase):
    password: str = Field(..., min_length=6, max_length=100)


class AdminUserCreate(UserCreate):
    is_active: bool = True
    is_admin: bool = False
    role_ids: List[int] = Field(default_factory=list)


class UserUpdate(BaseModel):
    username: Optional[str] = Field(None, min_length=3, max_length=50)
    email: Optional[EmailStr] = None
    display_name: Optional[str] = Field(None, max_length=100)
    avatar_url: Optional[str] = Field(None, max_length=500)
    bio: Optional[str] = Field(None, max_length=500)
    website: Optional[str] = Field(None, max_length=200)
    is_active: Optional[bool] = None
    is_admin: Optional[bool] = None


class UserLogin(BaseModel):
    username: str
    password: str


class PasswordChange(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=100)
    new_password: str = Field(..., min_length=6, max_length=100)


class UserRoleSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    description: Optional[str] = None
    level: int = 0
    is_system: bool = False


class User(UserBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    auth_user_id: Optional[str] = None
    ory_subject: Optional[str] = None
    avatar_url: Optional[str]
    bio: Optional[str]
    website: Optional[str]
    is_active: bool
    is_admin: bool
    created_at: datetime
    updated_at: datetime
    last_login: Optional[datetime]
    email_verified: bool = False
    plugin_count: Optional[int] = 0


class CurrentUser(User):
    level: int = 0
    roles: List[UserRoleSummary] = Field(default_factory=list)
    permissions: List[str] = Field(default_factory=list)
    account_summary: Optional[AccountSummary] = None


class AdminUser(User):
    level: int = 0
    roles: List[UserRoleSummary] = Field(default_factory=list)


class Token(BaseModel):
    access_token: str
    refresh_token: Optional[str] = None
    token_type: str = "bearer"


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., min_length=16)
