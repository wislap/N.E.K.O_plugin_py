from __future__ import annotations

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.auth_session import RefreshTokenSession
from app.models.email_verification import EmailVerificationToken
from app.models.notification import Notification
from app.models.permission import PermissionAuditLog, PermissionGroup, user_permission_groups
from app.models.plugin import Plugin
from app.models.plugin_rating import PluginRating
from app.models.plugin_submission import (
    PluginReviewCase,
    PluginReviewComment,
    PluginReviewEvent,
    PluginSubmission,
)
from app.models.review import Review
from app.models.user import User
from app.models.user_plugin_install import UserPluginInstall
from app.services.permission_service import PermissionService
from app.services.transactions import commit_or_rollback


class UserLifecycleConflict(ValueError):
    """Raised when a user operation conflicts with existing business data."""


class UserLifecycleService:
    """User lifecycle mutations with one explicit transaction boundary."""

    def __init__(self) -> None:
        self.permission_service = PermissionService()

    @staticmethod
    def load_user_query():
        return (
            select(User)
            .options(
                selectinload(User.permission_groups).selectinload(PermissionGroup.permissions),
                selectinload(User.permission_groups)
                .selectinload(PermissionGroup.inherited_groups)
                .selectinload(PermissionGroup.permissions),
                selectinload(User.permission_groups).selectinload(PermissionGroup.parent),
            )
            .execution_options(populate_existing=True)
        )

    async def get_user_for_admin(self, db: AsyncSession, user_id: int) -> User | None:
        result = await db.execute(self.load_user_query().where(User.id == user_id))
        return result.scalar_one_or_none()

    async def count_user_business_refs(self, db: AsyncSession, user_id: int) -> dict[str, int]:
        checks = {
            "插件": select(func.count(Plugin.id)).where(Plugin.author_id == user_id),
            "插件评论": select(func.count(Review.id)).where(Review.author_id == user_id),
            "插件评分": select(func.count(PluginRating.id)).where(PluginRating.reviewer_id == user_id),
            "审核提交": select(func.count(PluginSubmission.id)).where(PluginSubmission.author_id == user_id),
            "审核任务": select(func.count(PluginReviewCase.id)).where(
                or_(PluginReviewCase.opened_by == user_id, PluginReviewCase.closed_by == user_id)
            ),
            "审核评论": select(func.count(PluginReviewComment.id)).where(
                or_(
                    PluginReviewComment.author_id == user_id,
                    PluginReviewComment.resolved_by == user_id,
                )
            ),
            "审核事件": select(func.count(PluginReviewEvent.id)).where(
                PluginReviewEvent.actor_id == user_id
            ),
            "权限审计日志": select(func.count(PermissionAuditLog.id)).where(
                PermissionAuditLog.operator_id == user_id
            ),
        }
        refs: dict[str, int] = {}
        for label, query in checks.items():
            count = (await db.execute(query)).scalar() or 0
            if count:
                refs[label] = count
        return refs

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

        is_self = user.id == operator.id
        if is_self and update_dict.get("is_admin") is False:
            raise ValueError("不能降级当前登录用户")
        if is_self and update_dict.get("is_active") is False:
            raise ValueError("不能禁用当前登录用户")

        if "is_admin" in update_dict and not operator.is_admin:
            raise PermissionError("只有超级管理员可以调整超级管理员身份")

        if not is_self:
            self.permission_service.assert_can_manage_user(operator, user)

        await self._assert_unique_identity(db, user, update_dict)
        await self._assert_not_removing_last_admin(db, user, update_dict)

        try:
            async with commit_or_rollback(db):
                for field, value in update_dict.items():
                    setattr(user, field, value)
        except IntegrityError as exc:
            raise ValueError("用户名或邮箱已存在") from exc

        updated_user = await self.get_user_for_admin(db, user.id)
        return updated_user or user

    async def delete_user(
        self,
        db: AsyncSession,
        user_id: int,
        *,
        operator: User,
    ) -> None:
        user = await self.get_user_for_admin(db, user_id)
        if user is None:
            raise LookupError("用户不存在")
        if user.id == operator.id:
            raise ValueError("不能删除当前登录用户")

        self.permission_service.assert_can_manage_user(operator, user)
        await self._assert_not_deleting_last_admin(db, user)

        refs = await self.count_user_business_refs(db, user.id)
        if refs:
            detail = "用户存在业务数据，不能直接删除：" + "、".join(
                f"{label} {count} 条" for label, count in refs.items()
            )
            raise UserLifecycleConflict(detail)

        async with commit_or_rollback(db):
            await db.execute(delete(EmailVerificationToken).where(EmailVerificationToken.user_id == user.id))
            await db.execute(delete(RefreshTokenSession).where(RefreshTokenSession.user_id == user.id))
            await db.execute(delete(Notification).where(Notification.user_id == user.id))
            await db.execute(delete(UserPluginInstall).where(UserPluginInstall.user_id == user.id))
            await db.execute(delete(user_permission_groups).where(user_permission_groups.c.user_id == user.id))
            await db.delete(user)

    async def _assert_unique_identity(
        self,
        db: AsyncSession,
        user: User,
        update_dict: dict,
    ) -> None:
        if "username" in update_dict and update_dict["username"] != user.username:
            existing = await db.execute(select(User).where(User.username == update_dict["username"]))
            if existing.scalar_one_or_none():
                raise ValueError("用户名已存在")

        if "email" in update_dict and update_dict["email"] != user.email:
            existing = await db.execute(select(User).where(User.email == update_dict["email"]))
            if existing.scalar_one_or_none():
                raise ValueError("邮箱已存在")

    async def _assert_not_removing_last_admin(
        self,
        db: AsyncSession,
        user: User,
        update_dict: dict,
    ) -> None:
        if not user.is_admin:
            return

        removing_last_admin = (
            update_dict.get("is_admin") is False
            or update_dict.get("is_active") is False
        )
        if not removing_last_admin:
            return

        await self._assert_multiple_active_admins(db, "不能禁用或降级最后一个管理员")

    async def _assert_not_deleting_last_admin(
        self,
        db: AsyncSession,
        user: User,
    ) -> None:
        if user.is_admin and user.is_active:
            await self._assert_multiple_active_admins(db, "不能删除最后一个管理员")

    async def _assert_multiple_active_admins(
        self,
        db: AsyncSession,
        message: str,
    ) -> None:
        admin_count = (
            await db.execute(
                select(func.count(User.id)).where(
                    User.is_admin == True,
                    User.is_active == True,
                )
            )
        ).scalar() or 0
        if admin_count <= 1:
            raise ValueError(message)
