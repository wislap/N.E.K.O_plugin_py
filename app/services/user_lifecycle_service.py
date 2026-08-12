from __future__ import annotations
from app.i18n import tr

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.services.transactions import commit_or_rollback


class UserLifecycleService:
    """Market-local member access management.

    Identity lifecycle and every role/permission assignment belong to Auth. Market
    only owns the local ``is_active`` switch that controls access to Market data.
    """

    @staticmethod
    def load_user_query():
        return select(User).execution_options(populate_existing=True)

    async def get_user_for_admin(self, db: AsyncSession, user_id: int) -> User | None:
        result = await db.execute(self.load_user_query().where(User.id == user_id))
        return result.scalar_one_or_none()

    async def update_user(
        self,
        db: AsyncSession,
        user_id: int,
        update_dict: dict,
        *,
        operator: User,
    ) -> User:
        user = await self.get_user_for_admin(db, user_id)
        if user is None:
            raise LookupError(tr('api.auto.user_lifecycle_service.userDoesNotExist'))

        if set(update_dict) - {"is_active"}:
            raise ValueError(tr('api.auto.user_lifecycle_service.marketCanOnlyAdjustTheAccessStatusOf'))

        if user.id == operator.id and update_dict.get("is_active") is False:
            raise ValueError(tr('api.auto.user_lifecycle_service.cannotDisableCurrentlyLoggedInUser'))

        if user.id != operator.id and not operator.has_permission("system:user"):
            raise PermissionError(tr('api.auto.user_lifecycle_service.requiresUserManagementRights'))

        try:
            async with commit_or_rollback(db):
                user.is_active = update_dict["is_active"]
        except IntegrityError as exc:
            raise ValueError(tr('api.auto.user_lifecycle_service.unableToUpdateMarketAccessStatus')) from exc

        updated_user = await self.get_user_for_admin(db, user.id)
        return updated_user or user
