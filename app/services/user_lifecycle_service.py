from __future__ import annotations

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
            raise LookupError("用户不存在")

        if set(update_dict) - {"is_active"}:
            raise ValueError("Market 只能调整本站访问状态")

        if user.id == operator.id and update_dict.get("is_active") is False:
            raise ValueError("不能禁用当前登录用户")

        if user.id != operator.id and not operator.has_permission("system:user"):
            raise PermissionError("需要用户管理权限")

        try:
            async with commit_or_rollback(db):
                user.is_active = update_dict["is_active"]
        except IntegrityError as exc:
            raise ValueError("无法更新 Market 访问状态") from exc

        updated_user = await self.get_user_for_admin(db, user.id)
        return updated_user or user
