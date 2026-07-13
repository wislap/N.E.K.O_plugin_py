from __future__ import annotations

import logging
from urllib.parse import quote

import httpx

from app.core.config import settings
from app.models.user import User


logger = logging.getLogger(__name__)


class AuthorizationServiceUnavailable(RuntimeError):
    pass


class AuthAuthorizationService:
    """Adapter for the Auth Domain authorization control plane."""

    APPLICATION_CODE = "market"

    async def prepare(self, user: User) -> None:
        mode = settings.AUTHORIZATION_MODE
        if mode == "local":
            return
        if getattr(user, "_authorization_mode_prepared", None) == mode:
            return

        try:
            central_permissions = await self._fetch_permissions(user.auth_user_id)
        except AuthorizationServiceUnavailable:
            if mode == "shadow":
                logger.warning("Auth Domain authorization is unavailable during shadow comparison")
                return
            raise

        if mode == "central":
            user.set_authorization_permissions(central_permissions)
            user._authorization_mode_prepared = mode
            return

        local_permissions = self._known_permissions(user.get_all_permissions())
        comparable_central_permissions = self._known_permissions(central_permissions)
        if local_permissions != comparable_central_permissions:
            logger.warning(
                "Authorization shadow mismatch for auth_user_id=%s local=%s central=%s",
                user.auth_user_id,
                sorted(local_permissions),
                sorted(comparable_central_permissions),
            )
        user._authorization_mode_prepared = mode

    async def _fetch_permissions(self, auth_user_id: str | None) -> set[str]:
        if not auth_user_id:
            return set()
        base_url = settings.AUTH_DOMAIN_SERVICE_URL.strip().rstrip("/")
        if not base_url:
            raise AuthorizationServiceUnavailable("Auth Domain service URL is not configured")
        url = (
            f"{base_url}/internal/authorization/access/"
            f"{self.APPLICATION_CODE}/{quote(auth_user_id, safe='')}"
        )
        try:
            async with httpx.AsyncClient(timeout=settings.AUTHORIZATION_TIMEOUT_SECONDS) as client:
                response = await client.get(url, headers={
                    "accept": "application/json",
                    "x-authorization-token": settings.AUTHORIZATION_INTERNAL_TOKEN,
                })
        except httpx.HTTPError as exc:
            raise AuthorizationServiceUnavailable("Auth Domain authorization is unavailable") from exc
        if not response.is_success:
            raise AuthorizationServiceUnavailable(
                f"Auth Domain authorization returned HTTP {response.status_code}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise AuthorizationServiceUnavailable(
                "Auth Domain authorization returned an invalid payload"
            ) from exc
        permissions = payload.get("permissions") if isinstance(payload, dict) else None
        if not isinstance(permissions, list) or any(not isinstance(code, str) for code in permissions):
            raise AuthorizationServiceUnavailable("Auth Domain authorization returned an invalid payload")
        return set(permissions)

    @staticmethod
    def _known_permissions(permission_codes: set[str]) -> set[str]:
        # Shadow compares decisions Market can actually make. A local super-admin
        # wildcard therefore equals the complete set of declared Market permissions.
        from app.services.permission_service import PermissionService

        known = set(PermissionService.SYSTEM_PERMISSIONS)
        if "*" in permission_codes:
            return known
        return permission_codes.intersection(known)


auth_authorization_service = AuthAuthorizationService()
