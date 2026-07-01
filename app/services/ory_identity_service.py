from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.time import utc_now
from app.models.permission import PermissionGroup
from app.models.user import User


class OryIdentityConflictError(Exception):
    """Raised when one Ory identity would take over another Market user."""


async def sync_ory_user(db: AsyncSession, claims: dict[str, Any]) -> User:
    subject = claims["sub"]
    email = _email_from_claims(claims)
    email_verified = bool(claims.get("email_verified"))
    now = utc_now()

    user = await load_user_by_subject(db, subject)
    email_owner = await load_user_by_email(db, email)

    if user is None and email_owner is not None:
        if email_owner.ory_subject and email_owner.ory_subject != subject:
            raise OryIdentityConflictError("邮箱已绑定到另一个 Ory 身份")
        if settings.REQUIRE_EMAIL_VERIFICATION and not email_verified:
            raise OryIdentityConflictError("邮箱未验证，不能绑定已有 Market 用户")
        email_owner.ory_subject = subject
        user = email_owner

    if user is None:
        user = User(
            ory_subject=subject,
            username=await unique_username(db, _username_from_claims(claims)),
            email=email,
            display_name=claims.get("name") or claims.get("preferred_username"),
            hashed_password="",
            is_active=True,
            is_admin=_is_bootstrap_admin_email(email),
            must_change_password=False,
            email_verified_at=now if email_verified else None,
            last_login=now,
        )
        db.add(user)
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            existing = await load_user_by_subject(db, subject)
            if existing is not None:
                return existing
            raise OryIdentityConflictError("Ory 身份同步遇到 Market 用户唯一约束冲突") from exc
        return await load_user_by_subject(db, subject) or user

    if email_owner is not None and email_owner.id != user.id:
        raise OryIdentityConflictError("邮箱已属于另一个 Market 用户")

    email_changed = user.email != email
    user.email = email
    user.display_name = claims.get("name") or user.display_name
    user.last_login = now
    if email_verified and (email_changed or user.email_verified_at is None):
        user.email_verified_at = now
    elif email_changed:
        user.email_verified_at = None
    if _is_bootstrap_admin_email(email) and not user.is_admin:
        user.is_admin = True

    await db.commit()
    return await load_user_by_subject(db, subject) or user


def user_load_options():
    return (
        selectinload(User.permission_groups).selectinload(PermissionGroup.permissions),
        selectinload(User.permission_groups)
        .selectinload(PermissionGroup.inherited_groups)
        .selectinload(PermissionGroup.permissions),
        selectinload(User.permission_groups).selectinload(PermissionGroup.parent),
    )


async def load_user_by_subject(db: AsyncSession, subject: str) -> User | None:
    result = await db.execute(
        select(User)
        .options(*user_load_options())
        .where(User.ory_subject == subject)
        .where(User.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def load_user_by_email(db: AsyncSession, email: str) -> User | None:
    result = await db.execute(
        select(User)
        .options(*user_load_options())
        .where(User.email == email)
        .where(User.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def unique_username(db: AsyncSession, desired: str) -> str:
    base = desired[:50]
    candidate = base
    suffix = 2
    while await db.scalar(select(User.id).where(User.username == candidate)):
        suffix_text = f"-{suffix}"
        candidate = f"{base[:50 - len(suffix_text)]}{suffix_text}"
        suffix += 1
    return candidate


def _username_from_claims(claims: dict[str, Any]) -> str:
    raw = claims.get("preferred_username") or claims.get("email") or claims["sub"]
    raw = str(raw).split("@", 1)[0]
    username = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-_").lower()
    if len(username) < 3:
        username = f"ory-{username or 'user'}"
    return username


def _email_from_claims(claims: dict[str, Any]) -> str:
    email = claims.get("email")
    if isinstance(email, str) and email.strip():
        return email.strip().lower()
    subject = re.sub(r"[^A-Za-z0-9._-]+", "-", str(claims["sub"])).strip("-")
    return f"{subject or 'ory-user'}@ory.local".lower()


def _is_bootstrap_admin_email(email: Any) -> bool:
    if not isinstance(email, str) or not email.strip():
        return False
    admin_emails = {item.strip().lower() for item in settings.MARKET_BOOTSTRAP_ADMIN_EMAILS}
    return email.strip().lower() in admin_emails
