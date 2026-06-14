from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.user import User as UserModel
from app.schemas.common import MessageResponse
from app.schemas.user import CurrentUser, User, UserRoleSummary
from app.services.account_summary_service import build_account_summary


router = APIRouter()


@router.get("/auth/me", response_model=CurrentUser)
async def get_current_user_info(
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the current Ory-backed Market user projection."""
    payload = User.model_validate(current_user).model_dump()
    payload["level"] = current_user.effective_level
    payload["roles"] = [
        UserRoleSummary.model_validate(role).model_dump()
        for role in current_user.role_summaries
    ]
    payload["permissions"] = sorted(current_user.get_all_permissions())
    payload["account_summary"] = await build_account_summary(db, current_user)
    return payload


@router.post("/auth/logout", response_model=MessageResponse)
async def logout():
    """Market does not own the Ory session; clients clear local tokens."""
    return MessageResponse(message="登出成功")
