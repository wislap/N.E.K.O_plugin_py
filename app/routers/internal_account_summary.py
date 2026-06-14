from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.schemas.account_summary import AccountSummary
from app.services.account_summary_service import build_account_summary, get_user_by_ory_subject

router = APIRouter(prefix="/internal/account-summary", tags=["internal-account-summary"])


def require_internal_token(
    x_internal_token: str | None = Header(default=None, alias="x-internal-token"),
) -> None:
    if x_internal_token != settings.ACCOUNT_SUMMARY_INTERNAL_TOKEN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="invalid internal token",
        )


@router.get(
    "/by-ory-subject/{ory_subject}",
    response_model=AccountSummary,
    dependencies=[Depends(require_internal_token)],
)
async def get_account_summary_by_ory_subject(
    ory_subject: str,
    db: AsyncSession = Depends(get_db),
) -> AccountSummary:
    user = await get_user_by_ory_subject(db, ory_subject)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="market user not found",
        )

    return await build_account_summary(db, user)
