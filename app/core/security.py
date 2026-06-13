from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, Optional

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.context import CryptContext
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import get_db
from app.core.time import utc_now
from app.models.permission import PermissionGroup
from app.models.user import User


pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer(auto_error=False)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Legacy helper kept for non-auth tests and old data inspection."""
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """Legacy helper kept for tests that build business users directly."""
    return pwd_context.hash(password)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    raise RuntimeError("Local JWT access tokens have been removed; use Ory Hydra tokens.")


def create_refresh_token(data: dict, jti: str | None = None) -> str:
    raise RuntimeError("Local JWT refresh tokens have been removed; use Ory Hydra tokens.")


async def decode_token_with_key_rotation(token: str, db: AsyncSession) -> Optional[dict]:
    return None


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="无法验证 Ory 凭据",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if credentials is None or not credentials.credentials:
        raise credentials_exception

    token = credentials.credentials
    token_data = await _introspect_token(token)
    if not token_data.get("active"):
        raise credentials_exception

    _require_scopes(token_data)
    claims = await _claims_from_token_data(token, token_data)
    user = await _get_or_create_ory_user(db, claims)

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="用户已被禁用",
        )

    return user


async def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> Optional[User]:
    if credentials is None:
        return None

    try:
        return await get_current_user(credentials=credentials, db=db)
    except HTTPException:
        return None


def require_verified_user(current_user: User = Depends(get_current_user)) -> User:
    """Ory-authenticated users are accepted for Market publishing actions."""
    return current_user


async def get_or_create_debug_user(db: AsyncSession) -> User:
    raise RuntimeError("Debug auth has been removed; use Ory Auth Web.")


async def get_current_active_user(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="用户未激活",
        )
    return current_user


async def get_current_admin_user(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="需要管理员权限",
        )
    return current_user


class RoleChecker:
    def __init__(self, allowed_roles: list):
        self.allowed_roles = allowed_roles

    def __call__(self, user: User = Depends(get_current_user)):
        if not user.is_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="权限不足",
            )
        return user


class PermissionChecker:
    def __init__(self, permission_code: str):
        self.permission_code = permission_code

    def __call__(self, user: User = Depends(get_current_user)):
        if not user.has_permission(self.permission_code):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"需要权限: {self.permission_code}",
            )
        return user


class AnyPermissionChecker:
    def __init__(self, permission_codes: list):
        self.permission_codes = permission_codes

    def __call__(self, user: User = Depends(get_current_user)):
        if not user.has_any_permission(self.permission_codes):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"需要以下任意权限: {', '.join(self.permission_codes)}",
            )
        return user


class AllPermissionsChecker:
    def __init__(self, permission_codes: list):
        self.permission_codes = permission_codes

    def __call__(self, user: User = Depends(get_current_user)):
        if not user.has_all_permissions(self.permission_codes):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"需要以下所有权限: {', '.join(self.permission_codes)}",
            )
        return user


def require_permission(permission_code: str):
    return Depends(PermissionChecker(permission_code))


def require_any_permission(permission_codes: list):
    return Depends(AnyPermissionChecker(permission_codes))


def require_all_permissions(permission_codes: list):
    return Depends(AllPermissionsChecker(permission_codes))


async def _introspect_token(token: str) -> dict[str, Any]:
    url = f"{settings.ORY_HYDRA_ADMIN_URL.rstrip('/')}/admin/oauth2/introspect"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.post(
                url,
                data={"token": token},
                headers={"accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Ory Hydra introspection 不可用",
        ) from exc

    if response.status_code in {400, 401, 403}:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="无法验证 Ory 凭据",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Ory Hydra introspection 失败",
        )
    return response.json()


async def _claims_from_token_data(token: str, token_data: dict[str, Any]) -> dict[str, Any]:
    ext = token_data.get("ext")
    claims: dict[str, Any] = ext if isinstance(ext, dict) else {}
    subject = _string_claim(claims, "sub") or _string_claim(claims, "identity_id") or _string_claim(token_data, "sub")

    if not subject:
        userinfo = await _fetch_userinfo(token)
        claims = {**userinfo, **claims}
        subject = _string_claim(claims, "sub") or _string_claim(claims, "identity_id")

    if not subject:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Ory token 缺少 subject",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return {
        "sub": subject,
        "email": _string_claim(claims, "email"),
        "email_verified": _bool_claim(claims, "email_verified"),
        "name": _string_claim(claims, "name"),
        "preferred_username": _string_claim(claims, "preferred_username"),
        "client_id": _string_claim(token_data, "client_id"),
        "scope": _string_claim(token_data, "scope"),
    }


async def _fetch_userinfo(token: str) -> dict[str, Any]:
    url = f"{settings.ORY_HYDRA_PUBLIC_URL.rstrip('/')}/userinfo"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(
                url,
                headers={"accept": "application/json", "authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError:
        return {}

    if not response.is_success:
        return {}
    payload = response.json()
    return payload if isinstance(payload, dict) else {}


def _require_scopes(token_data: dict[str, Any]) -> None:
    required = {scope.strip() for scope in settings.ORY_REQUIRED_SCOPES if scope.strip()}
    if not required:
        return

    granted = set((_string_claim(token_data, "scope") or "").split())
    missing = required - granted
    if missing:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Ory token 缺少 scope: {', '.join(sorted(missing))}",
        )


async def _get_or_create_ory_user(db: AsyncSession, claims: dict[str, Any]) -> User:
    subject = claims["sub"]
    now = utc_now()
    user = await _load_user_by_subject(db, subject)
    email = _email_from_claims(claims)
    is_bootstrap_admin = _is_bootstrap_admin_email(claims.get("email"))

    if user is None and claims.get("email_verified"):
        user = await _load_user_by_email(db, email)
        if user is not None and not user.ory_subject:
            user.ory_subject = subject

    if user is None:
        user = User(
            ory_subject=subject,
            username=await _unique_username(db, _username_from_claims(claims)),
            email=email,
            display_name=claims.get("name") or claims.get("preferred_username"),
            hashed_password="",
            is_active=True,
            is_admin=is_bootstrap_admin,
            must_change_password=False,
            email_verified_at=now if claims.get("email_verified") else None,
            last_login=now,
        )
        db.add(user)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            existing = await _load_user_by_subject(db, subject)
            if existing is not None:
                return existing
            raise
        return await _load_user_by_subject(db, subject) or user

    user.email = email
    user.display_name = claims.get("name") or user.display_name
    user.last_login = now
    if claims.get("email_verified") and user.email_verified_at is None:
        user.email_verified_at = now
    if is_bootstrap_admin and not user.is_admin:
        user.is_admin = True

    await db.commit()
    return await _load_user_by_subject(db, subject) or user


def _user_load_options():
    return (
        selectinload(User.permission_groups).selectinload(PermissionGroup.permissions),
        selectinload(User.permission_groups)
        .selectinload(PermissionGroup.inherited_groups)
        .selectinload(PermissionGroup.permissions),
        selectinload(User.permission_groups).selectinload(PermissionGroup.parent),
    )


async def _load_user_by_subject(db: AsyncSession, subject: str) -> User | None:
    result = await db.execute(
        select(User)
        .options(*_user_load_options())
        .where(User.ory_subject == subject)
        .where(User.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def _load_user_by_email(db: AsyncSession, email: str) -> User | None:
    result = await db.execute(
        select(User)
        .options(*_user_load_options())
        .where(User.email == email)
        .where(User.deleted_at.is_(None))
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def _unique_username(db: AsyncSession, desired: str) -> str:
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


def _string_claim(source: dict[str, Any], key: str) -> str | None:
    value = source.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _bool_claim(source: dict[str, Any], key: str) -> bool:
    value = source.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in {"true", "1", "yes"}
    return False
