from __future__ import annotations
from app.i18n import tr

from datetime import timedelta
import secrets
from typing import Any, Optional

import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.time import utc_now
from app.models.user import User
from app.services.ory_identity_service import OryIdentityConflictError, sync_ory_user
from app.services.auth_authorization_service import (
    AuthorizationServiceUnavailable,
    auth_authorization_service,
)


pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security = HTTPBearer(auto_error=False)

DEBUG_AUTH_USER_ID = "local-debug-admin"
DEBUG_ADMIN_PERMISSION_CODES = frozenset({
    "authorization:manage",
    "plugin:category",
    "plugin:manage",
    "plugin:review",
    "plugin:signature",
    "plugin:zone",
    "system:logs",
    "system:role",
    "system:settings",
    "system:user",
})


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
    user, _token_data = await _authenticate_ory_user(credentials, db)
    return user


async def get_current_desktop_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Require a valid Auth token issued to the N.E.K.O desktop public client."""
    user, token_data = await _authenticate_ory_user(credentials, db)
    client_id = _string_claim(token_data, "client_id")
    if client_id != settings.DESKTOP_OAUTH_CLIENT_ID:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=tr('api.auto.security.thisInterfaceOnlyAcceptsNEKO'),
        )
    return user


async def _authenticate_ory_user(
    credentials: Optional[HTTPAuthorizationCredentials],
    db: AsyncSession,
) -> tuple[User, dict[str, Any]]:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=tr('api.auto.security.unableToVerifyOryCredentials2'),
        headers={"WWW-Authenticate": "Bearer"},
    )

    if _is_local_debug_admin_token(credentials):
        return await get_or_create_debug_user(db), {"client_id": "local-debug-admin"}

    if credentials is None or not credentials.credentials:
        raise credentials_exception

    token = credentials.credentials
    token_data = await _introspect_token(token)
    if not token_data.get("active"):
        raise credentials_exception

    _require_issuer(token_data)
    _require_scopes(token_data)
    claims = await _claims_from_token_data(token, token_data)
    try:
        user = await sync_ory_user(db, claims)
    except OryIdentityConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=tr('api.auto.security.userHasBeenDisabled'),
        )

    await _prepare_authorization(user)

    return user, token_data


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
    """Require an active Ory-backed Market user with a verified email address."""
    if settings.REQUIRE_EMAIL_VERIFICATION and not current_user.email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=tr('api.auto.security.pleaseVerifyYourEmailFirst'),
        )
    return current_user


async def get_or_create_debug_user(db: AsyncSession) -> User:
    """Return the explicit local-only administrator used for UI/API debugging."""
    result = await db.execute(
        select(User).where(User.auth_user_id == DEBUG_AUTH_USER_ID)
    )
    user = result.scalar_one_or_none()
    if user is None:
        user = User(
            username=settings.DEBUG_AUTH_USERNAME,
            email=settings.DEBUG_AUTH_EMAIL,
            auth_user_id=DEBUG_AUTH_USER_ID,
            ory_subject=DEBUG_AUTH_USER_ID,
            display_name="Local Debug Administrator",
            is_active=True,
            email_verified_at=utc_now(),
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    user.set_authorization_access(permissions=set(DEBUG_ADMIN_PERMISSION_CODES))
    return user


async def get_current_active_user(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=tr('api.auto.security.userIsNotActivated'),
        )
    return current_user


class PermissionChecker:
    def __init__(self, permission_code: str):
        self.permission_code = permission_code

    async def __call__(self, user: User = Depends(get_current_user)):
        await _prepare_authorization(user)
        if not user.has_permission(self.permission_code):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=tr('api.auto.security.permissionRequiredValue', value1=self.permission_code),
            )
        return user


class AnyPermissionChecker:
    def __init__(self, permission_codes: list):
        self.permission_codes = permission_codes

    async def __call__(self, user: User = Depends(get_current_user)):
        await _prepare_authorization(user)
        if not user.has_any_permission(self.permission_codes):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=tr('api.auto.security.requiresAnyOfTheFollowingPermissionsValue', value1=', '.join(self.permission_codes)),
            )
        return user


class AllPermissionsChecker:
    def __init__(self, permission_codes: list):
        self.permission_codes = permission_codes

    async def __call__(self, user: User = Depends(get_current_user)):
        await _prepare_authorization(user)
        if not user.has_all_permissions(self.permission_codes):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=tr('api.auto.security.allOfTheFollowingPermissionsAreRequiredValue', value1=', '.join(self.permission_codes)),
            )
        return user


def require_permission(permission_code: str):
    return Depends(PermissionChecker(permission_code))


def require_any_permission(permission_codes: list):
    return Depends(AnyPermissionChecker(permission_codes))


def require_all_permissions(permission_codes: list):
    return Depends(AllPermissionsChecker(permission_codes))


async def _prepare_authorization(user: User) -> None:
    try:
        await auth_authorization_service.prepare(user)
    except AuthorizationServiceUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=tr('api.auto.security.authPermissionServiceIsNotAvailable'),
        ) from exc


def _is_local_debug_admin_token(
    credentials: Optional[HTTPAuthorizationCredentials],
) -> bool:
    """Accept the configured debug token only when development debug auth is enabled."""
    return bool(
        settings.debug_auth_enabled
        and settings.DEBUG_AUTH_IS_ADMIN
        and settings.DEBUG_AUTH_TOKEN
        and credentials is not None
        and credentials.credentials
        and secrets.compare_digest(credentials.credentials, settings.DEBUG_AUTH_TOKEN)
    )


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
            detail=tr('api.auto.security.oryHydraIntrospectionNotAvailable'),
        ) from exc

    if response.status_code in {400, 401, 403}:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=tr('api.auto.security.unableToVerifyOryCredentials2'),
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not response.is_success:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=tr('api.auto.security.oryHydraIntrospectionFailed'),
        )
    return response.json()


async def _claims_from_token_data(token: str, token_data: dict[str, Any]) -> dict[str, Any]:
    ext = token_data.get("ext")
    claims: dict[str, Any] = ext if isinstance(ext, dict) else {}
    auth_user_id = _string_claim(claims, "auth_user_id")
    identity_id = _string_claim(claims, "identity_id")
    kratos_identity_id = _string_claim(claims, "kratos_identity_id")
    subject = auth_user_id or _string_claim(claims, "sub") or _string_claim(token_data, "sub") or identity_id

    if not subject:
        userinfo = await _fetch_userinfo(token)
        claims = {**userinfo, **claims}
        auth_user_id = _string_claim(claims, "auth_user_id")
        identity_id = _string_claim(claims, "identity_id")
        kratos_identity_id = _string_claim(claims, "kratos_identity_id")
        subject = auth_user_id or _string_claim(claims, "sub") or identity_id

    if not subject:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=tr('api.auto.security.oryTokenIsMissingSubject'),
            headers={"WWW-Authenticate": "Bearer"},
        )

    return {
        "sub": subject,
        "auth_user_id": auth_user_id,
        "identity_id": identity_id,
        "kratos_identity_id": kratos_identity_id,
        "login_method_id": _string_claim(claims, "login_method_id"),
        "login_method_kind": _string_claim(claims, "login_method_kind"),
        "provider": _string_claim(claims, "provider"),
        "provider_subject": _string_claim(claims, "provider_subject"),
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
            detail=tr('api.auto.security.oryTokenIsMissingScopeValue', value1=', '.join(sorted(missing))),
        )


def _require_issuer(token_data: dict[str, Any]) -> None:
    issuer = _string_claim(token_data, "iss")
    expected = settings.ORY_ISSUER.rstrip("/") + "/"
    if issuer and issuer.rstrip("/") + "/" != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=tr('api.auto.security.oryTokenIssuerDoesNotMatch'),
            headers={"WWW-Authenticate": "Bearer"},
        )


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
