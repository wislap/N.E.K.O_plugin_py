from __future__ import annotations

from urllib.parse import quote

import httpx

from app.core.config import settings
from app.models.user import User


class AuthorizationServiceUnavailable(RuntimeError):
    pass


class AuthAuthorizationService:
    """Adapter for the Auth Domain authorization control plane."""

    APPLICATION_CODE = "market"

    async def prepare(self, user: User) -> None:
        if user.authorization_prepared:
            return
        roles, permissions = await self._fetch_access(user.auth_user_id)
        user.set_authorization_access(roles=roles, permissions=permissions)

    async def _fetch_access(self, auth_user_id: str | None) -> tuple[set[str], set[str]]:
        if not auth_user_id:
            return set(), set()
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
        if not isinstance(payload, dict):
            raise AuthorizationServiceUnavailable("Auth Domain authorization returned an invalid payload")
        roles = payload.get("roles")
        permissions = payload.get("permissions")
        if payload.get("applicationCode") != self.APPLICATION_CODE:
            raise AuthorizationServiceUnavailable("Auth Domain authorization returned the wrong application")
        if payload.get("authUserId") != auth_user_id:
            raise AuthorizationServiceUnavailable("Auth Domain authorization returned the wrong subject")
        if not isinstance(roles, list) or any(not isinstance(code, str) for code in roles):
            raise AuthorizationServiceUnavailable("Auth Domain authorization returned invalid roles")
        if not isinstance(permissions, list) or any(not isinstance(code, str) for code in permissions):
            raise AuthorizationServiceUnavailable("Auth Domain authorization returned invalid permissions")
        return set(roles), set(permissions)


auth_authorization_service = AuthAuthorizationService()
