from app.i18n import tr
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import DEBUG_AUTH_USER_ID, get_current_user
from app.models.user import User as UserModel
from app.schemas.common import MessageResponse
from app.schemas.user import CurrentUser
from app.services.account_summary_service import build_account_summary
from app.services.current_user_profile_service import (
    AuthUserNotActive,
    PersonalizationSourceUnavailable,
    resolve_current_user_profile,
)


router = APIRouter()


@router.get("/auth/me", response_model=CurrentUser)
async def get_current_user_info(
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return the current Ory-backed Market user projection."""
    account_summary = await build_account_summary(db, current_user)
    if current_user.auth_user_id is None or (
        settings.debug_auth_enabled
        and settings.DEBUG_AUTH_IS_ADMIN
        and current_user.auth_user_id == DEBUG_AUTH_USER_ID
    ):
        return CurrentUser(
            id=current_user.id,
            username=current_user.username,
            email=current_user.email,
            display_name=current_user.display_name,
            avatar_url=current_user.avatar_url,
            bio=current_user.bio,
            is_active=current_user.is_active,
            created_at=current_user.created_at,
            updated_at=current_user.updated_at,
            last_login=current_user.last_login,
            email_verified=current_user.email_verified,
            permissions=sorted(current_user.get_all_permissions()),
            account_summary=account_summary,
        )

    try:
        profile = await resolve_current_user_profile(current_user.auth_user_id)
    except AuthUserNotActive as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"auth_user_{exc.state}",
        ) from exc
    except PersonalizationSourceUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"{exc.source}_personalization_unavailable",
        ) from exc

    username = profile.username or f"user-{current_user.id}"
    account_summary.market_user.username = username
    account_summary.market_user.display_name = profile.display_name
    account_summary.market_user.avatar_url = profile.avatar_url
    return CurrentUser(
        id=current_user.id,
        username=username,
        email=profile.email,
        display_name=profile.display_name,
        avatar_url=profile.avatar_url,
        bio=profile.bio,
        is_active=current_user.is_active,
        created_at=current_user.created_at,
        updated_at=current_user.updated_at,
        last_login=current_user.last_login,
        email_verified=profile.email_verified,
        permissions=sorted(current_user.get_all_permissions()),
        account_summary=account_summary,
    )


@router.post("/auth/logout", response_model=MessageResponse)
async def logout():
    """Market does not own the Ory session; clients clear local tokens."""
    return MessageResponse(message=tr('api.auto.auth.logoutSuccessful'))
