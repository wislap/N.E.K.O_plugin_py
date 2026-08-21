from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.developer_dashboard import DeveloperDashboard, DeveloperDashboardPlugin
from app.services.analytics_service import analytics_service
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


@router.get("/analytics/trend")
async def get_analytics_trend(
    period: Literal["7d", "30d", "90d"] = "7d",
    plugin_id: int | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get trend data for the specified period.
    
    Args:
        period: Time range (7d, 30d, or 90d)
        plugin_id: Optional plugin ID to filter by
        
    Returns:
        Trend data with daily aggregations
    """
    days_map = {"7d": 7, "30d": 30, "90d": 90}
    days = days_map[period]
    
    trends = await analytics_service.get_trend(
        db,
        plugin_id=plugin_id,
        author_id=current_user.id if not plugin_id else None,
        days=days,
    )
    
    return {
        "period": period,
        "plugin_id": plugin_id,
        "trends": trends,
    }


@router.get("/analytics/summary")
async def get_analytics_summary(
    period: Literal["7d", "30d", "90d"] = "30d",
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get per-plugin summary statistics.
    
    Args:
        period: Time range for aggregation
        
    Returns:
        Summary statistics per plugin
    """
    days_map = {"7d": 7, "30d": 30, "90d": 90}
    days = days_map[period]
    
    summaries = await analytics_service.get_plugin_summary(
        db,
        author_id=current_user.id,
        days=days,
    )
    
    return {
        "period": period,
        "by_plugin": summaries,
    }
