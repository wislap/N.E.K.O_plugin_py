from app.i18n import tr
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, func, select

from app.core.database import get_db
from app.core.security import get_current_user, get_current_user_optional
from app.schemas.common import PaginatedResponse
from app.schemas.plugin import PublicCatalogPluginList, PluginSearchParams
from app.schemas.user import PublicAuthor, PublicAuthorStats, User, UserUpdate
from app.models.plugin import Plugin as PluginModel, PluginStatus
from app.models.user import User as UserModel
from app.services.plugin_projection import attach_latest_version
from app.services.plugin_service import PluginService
from app.services.public_author_projection_service import (
    attach_public_authors,
    resolve_public_authors,
)

router = APIRouter()


async def _get_public_author(
    db: AsyncSession,
    author_id: int,
) -> PublicAuthor | None:
    result = await db.execute(
        select(
            UserModel.id,
            UserModel.username,
            UserModel.display_name,
            UserModel.avatar_url,
            UserModel.bio,
            UserModel.website,
            func.count(PluginModel.id).label("published_plugins"),
            func.coalesce(func.sum(PluginModel.download_count), 0).label(
                "total_downloads"
            ),
            func.coalesce(func.sum(PluginModel.likes), 0).label("total_likes"),
        )
        .join(
            PluginModel,
            and_(
                PluginModel.author_id == UserModel.id,
                PluginModel.status == PluginStatus.APPROVED,
            ),
        )
        .where(UserModel.id == author_id)
        .where(UserModel.is_active.is_(True))
        .where(UserModel.deleted_at.is_(None))
        .group_by(
            UserModel.id,
            UserModel.username,
            UserModel.display_name,
            UserModel.avatar_url,
            UserModel.bio,
            UserModel.website,
        )
    )
    row = result.mappings().one_or_none()
    if row is None:
        return None
    return PublicAuthor(
        id=row["id"],
        username=row["username"],
        display_name=row["display_name"],
        avatar_url=row["avatar_url"],
        bio=row["bio"],
        website=row["website"],
        stats=PublicAuthorStats(
            published_plugins=int(row["published_plugins"]),
            total_downloads=int(row["total_downloads"]),
            total_likes=int(row["total_likes"]),
        ),
    )


@router.get("/authors/{author_id}", response_model=PublicAuthor)
async def get_public_author(
    author_id: int,
    db: AsyncSession = Depends(get_db),
):
    author = await _get_public_author(db, author_id)
    if author is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.users.theAuthorDoesNotExistOrThereIs2'),
        )
    resolution = (
        await resolve_public_authors(db, [author_id], include_bio=True)
    ).get(author_id)
    if resolution is None:
        return author
    projected = resolution.author
    return author.model_copy(
        update={
            "username": projected.username,
            "display_name": projected.display_name,
            "avatar_url": projected.avatar_url,
            "bio": (
                None
                if resolution.suppress_profile
                else resolution.bio
                if resolution.linked
                else author.bio
            ),
            "website": None if resolution.suppress_profile else author.website,
        }
    )


@router.get(
    "/authors/{author_id}/plugins",
    response_model=PaginatedResponse[PublicCatalogPluginList],
)
async def get_public_author_plugins(
    author_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: UserModel | None = Depends(get_current_user_optional),
):
    if await _get_public_author(db, author_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.users.theAuthorDoesNotExistOrThereIs2'),
        )
    result = await PluginService.get_plugins(
        db,
        PluginSearchParams(),
        page=page,
        page_size=page_size,
        author_id=author_id,
    )
    await attach_latest_version(db, result.items)
    await attach_public_authors(db, result.items)
    await PluginService.attach_liked_by_current_user(
        db,
        result.items,
        current_user.id if current_user else None,
    )
    return result


@router.get("/users/{user_id}", response_model=User)
async def get_user(
    user_id: int,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    获取用户详情
    """
    result = await db.execute(
        select(UserModel).where(UserModel.id == user_id)
    )
    user = result.scalar_one_or_none()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.user_lifecycle_service.userDoesNotExist')
        )
    if user.id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=tr('api.auto.users.noPermissionToViewThisUser')
        )
    
    return user


@router.put("/users/{user_id}", response_model=User)
async def update_user(
    user_id: int,
    update_data: UserUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    更新用户信息（需要本人或管理员权限）
    """
    result = await db.execute(
        select(UserModel).where(UserModel.id == user_id)
    )
    user = result.scalar_one_or_none()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.user_lifecycle_service.userDoesNotExist')
        )
    
    if user.id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=tr('api.auto.users.noPermissionToModifyThisUser')
        )
    
    update_dict = update_data.model_dump(exclude_unset=True)
    admin_only_fields = {"username", "email", "is_active"}
    update_dict = {
        key: value for key, value in update_dict.items()
        if key not in admin_only_fields
    }

    if "username" in update_dict and update_dict["username"] != user.username:
        existing = await db.execute(
            select(UserModel).where(UserModel.username == update_dict["username"])
        )
        if existing.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=tr('api.auto.users.usernameAlreadyExists')
            )

    if "email" in update_dict and update_dict["email"] != user.email:
        existing = await db.execute(
            select(UserModel).where(UserModel.email == update_dict["email"])
        )
        if existing.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=tr('api.auto.users.emailAlreadyExists')
            )

    for field, value in update_dict.items():
        setattr(user, field, value)
    
    await db.commit()
    await db.refresh(user)
    return user


