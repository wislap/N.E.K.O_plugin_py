from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.developer_dashboard import DeveloperDashboard, DeveloperDashboardPlugin
from app.services.developer_dashboard_service import developer_dashboard_service


router = APIRouter(prefix="/me/developer-dashboard", tags=["developer-dashboard"])


@router.get("", response_model=DeveloperDashboard)
async def get_developer_dashboard(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DeveloperDashboard:
    return await developer_dashboard_service.build(db, user=current_user)


@router.get("/plugins", response_model=list[DeveloperDashboardPlugin])
async def get_developer_plugins(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[DeveloperDashboardPlugin]:
    return await developer_dashboard_service.list_plugins(
        db,
        author_id=current_user.id,
    )
