from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import PermissionChecker
from app.models.user import User as UserModel
from app.schemas.common import MessageResponse, PaginatedResponse
from app.schemas.user import AdminUser, AdminUserCreate, UserUpdate
from app.services.user_lifecycle_service import (
    UserLifecycleConflict,
    UserLifecycleService,
)

router = APIRouter(prefix="/users", tags=["admin-users"])
require_user_management = PermissionChecker("system:user")


def _map_lifecycle_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, UserLifecycleConflict):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("", response_model=PaginatedResponse[AdminUser])
async def list_users(
    q: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: UserModel = Depends(require_user_management),
    db: AsyncSession = Depends(get_db),
):
    filters = []
    if q:
        keyword = f"%{q}%"
        filters.append(
            or_(
                UserModel.username.ilike(keyword),
                UserModel.email.ilike(keyword),
                UserModel.display_name.ilike(keyword),
            )
        )

    query = UserLifecycleService.load_user_query()
    query = query.where(UserModel.deleted_at.is_(None))
    count_query = select(func.count(UserModel.id)).where(UserModel.deleted_at.is_(None))
    if filters:
        query = query.where(*filters)
        count_query = count_query.where(*filters)

    total = (await db.execute(count_query)).scalar() or 0
    total_pages = (total + page_size - 1) // page_size
    result = await db.execute(
        query.order_by(UserModel.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return PaginatedResponse(
        items=list(result.scalars().all()),
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
        has_next=page < total_pages,
        has_prev=page > 1,
    )


@router.post("", response_model=AdminUser, status_code=status.HTTP_201_CREATED)
async def create_user(
    create_data: AdminUserCreate,
    current_user: UserModel = Depends(require_user_management),
    db: AsyncSession = Depends(get_db),
):
    service = UserLifecycleService()
    try:
        return await service.create_user(
            db,
            username=create_data.username,
            email=create_data.email,
            password=create_data.password,
            display_name=create_data.display_name,
            is_active=create_data.is_active,
            is_admin=create_data.is_admin,
            role_ids=create_data.role_ids,
            operator=current_user,
        )
    except (LookupError, PermissionError, UserLifecycleConflict, ValueError) as e:
        raise _map_lifecycle_error(e)


@router.put("/{user_id}", response_model=AdminUser)
async def update_user(
    user_id: int,
    update_data: UserUpdate,
    current_user: UserModel = Depends(require_user_management),
    db: AsyncSession = Depends(get_db),
):
    service = UserLifecycleService()
    update_dict = update_data.model_dump(exclude_unset=True)
    try:
        return await service.update_user(db, user_id, update_dict, operator=current_user)
    except (LookupError, PermissionError, UserLifecycleConflict, ValueError) as e:
        raise _map_lifecycle_error(e)


@router.delete("/{user_id}", response_model=MessageResponse)
async def delete_user(
    user_id: int,
    current_user: UserModel = Depends(require_user_management),
    db: AsyncSession = Depends(get_db),
):
    service = UserLifecycleService()
    try:
        await service.delete_user(db, user_id, operator=current_user)
    except (LookupError, PermissionError, UserLifecycleConflict, ValueError) as e:
        raise _map_lifecycle_error(e)
    return MessageResponse(message="用户已删除")
