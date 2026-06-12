from fastapi import APIRouter, Depends

from app.core.security import get_current_user
from app.models.user import User as UserModel
from app.schemas.common import MessageResponse
from app.schemas.user import User


router = APIRouter()


@router.get("/auth/me", response_model=User)
async def get_current_user_info(
    current_user: UserModel = Depends(get_current_user),
):
    """Return the current Ory-backed Market user projection."""
    return current_user


@router.post("/auth/logout", response_model=MessageResponse)
async def logout():
    """Market does not own the Ory session; clients clear local tokens."""
    return MessageResponse(message="登出成功")
