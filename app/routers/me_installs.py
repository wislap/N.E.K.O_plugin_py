from app.i18n import tr
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.database_dialects import conflict_insert
from app.core.config import settings
from app.core.security import get_current_desktop_user, get_current_user
from app.core.time import utc_now
from app.models.plugin import Plugin, PluginStatus
from app.models.user import User
from app.models.user_plugin_install import UserPluginInstall

router = APIRouter(prefix="/me/installs", tags=["me-installs"])


class UserPluginInstallCreate(BaseModel):
    plugin_id: int
    version: str | None = Field(default=None, max_length=50)
    channel: str | None = Field(default=None, max_length=16)
    package_sha256: str | None = Field(default=None, max_length=64)
    payload_hash: str | None = Field(default=None, max_length=128)
    installed_plugin_id: str | None = Field(default=None, max_length=100)
    client_id: str = Field(default="neko-desktop", max_length=50)


class UserPluginInstallResponse(BaseModel):
    id: int
    plugin_id: int
    version: str | None
    channel: str | None
    package_sha256: str | None
    payload_hash: str | None
    installed_plugin_id: str | None
    client_id: str
    installed_at: datetime
    last_seen_at: datetime

    model_config = {"from_attributes": True}


@router.get("", response_model=list[UserPluginInstallResponse])
async def list_my_installs(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List plugins this Market account has installed through N.E.K.O."""
    result = await db.execute(
        select(UserPluginInstall)
        .where(UserPluginInstall.user_id == current_user.id)
        .order_by(UserPluginInstall.last_seen_at.desc())
    )
    return list(result.scalars().all())


@router.post("", response_model=UserPluginInstallResponse, status_code=status.HTTP_201_CREATED)
async def record_my_install(
    payload: UserPluginInstallCreate,
    current_user: User = Depends(get_current_desktop_user),
    db: AsyncSession = Depends(get_db),
):
    """Upsert a verified user install record reported by the desktop client."""
    plugin = await db.get(Plugin, payload.plugin_id)
    if not plugin or plugin.status != PluginStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=tr('api.auto.reviews.thePluginDoesNotExistOrHasNot3'),
        )

    now = utc_now()
    insert_install = conflict_insert(db, UserPluginInstall).values(
        user_id=current_user.id,
        plugin_id=payload.plugin_id,
        version=payload.version,
        channel=payload.channel,
        package_sha256=payload.package_sha256,
        payload_hash=payload.payload_hash,
        installed_plugin_id=payload.installed_plugin_id,
        client_id=settings.DESKTOP_OAUTH_CLIENT_ID,
        installed_at=now,
        last_seen_at=now,
        created_at=now,
        updated_at=now,
    )
    await db.execute(
        insert_install.on_conflict_do_update(
            index_elements=[
                UserPluginInstall.user_id,
                UserPluginInstall.plugin_id,
            ],
            set_={
                "version": insert_install.excluded.version,
                "channel": insert_install.excluded.channel,
                "package_sha256": insert_install.excluded.package_sha256,
                "payload_hash": insert_install.excluded.payload_hash,
                "installed_plugin_id": insert_install.excluded.installed_plugin_id,
                "client_id": insert_install.excluded.client_id,
                "last_seen_at": insert_install.excluded.last_seen_at,
                "updated_at": insert_install.excluded.updated_at,
            },
        )
    )
    await db.commit()

    result = await db.execute(
        select(UserPluginInstall).where(
            UserPluginInstall.user_id == current_user.id,
            UserPluginInstall.plugin_id == payload.plugin_id,
        )
    )
    return result.scalar_one()
