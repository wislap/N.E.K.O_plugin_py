import httpx
import pytest
import respx
from fastapi import HTTPException

from app.core.config import settings
from app.core.security import PermissionChecker
from app.models.user import User
from app.services.auth_authorization_service import (
    AuthAuthorizationService,
    AuthorizationServiceUnavailable,
)


@pytest.mark.asyncio
@respx.mock
async def test_auth_authorization_is_the_only_permission_source(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_DOMAIN_SERVICE_URL", "http://auth-domain:3000")
    respx.get(
        "http://auth-domain:3000/internal/authorization/access/market/auth-user-1"
    ).mock(return_value=httpx.Response(200, json={
        "authUserId": "auth-user-1",
        "applicationCode": "market",
        "roles": ["plugin_admin"],
        "permissions": ["plugin:review"],
    }))
    user = User(
        username="central-user",
        email="central@example.test",
        auth_user_id="auth-user-1",
        is_admin=True,
        is_active=True,
    )

    await AuthAuthorizationService().prepare(user)

    assert user.authorization_roles == ["plugin_admin"]
    assert user.has_permission("plugin:review") is True
    assert user.has_permission("system:user") is False
    assert user.get_all_permissions() == {"plugin:review"}


@pytest.mark.asyncio
@respx.mock
async def test_permission_checker_fails_closed_when_auth_is_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_DOMAIN_SERVICE_URL", "http://auth-domain:3000")
    respx.get(
        "http://auth-domain:3000/internal/authorization/access/market/auth-user-2"
    ).mock(return_value=httpx.Response(503, json={"code": "unavailable"}))
    user = User(
        username="central-user-2",
        email="central2@example.test",
        auth_user_id="auth-user-2",
        is_admin=True,
        is_active=True,
    )

    with pytest.raises(HTTPException) as exc_info:
        await PermissionChecker("plugin:review")(user)

    assert exc_info.value.status_code == 503
    assert user.has_permission("plugin:review") is False


@pytest.mark.asyncio
@respx.mock
async def test_invalid_auth_payload_is_reported_as_service_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_DOMAIN_SERVICE_URL", "http://auth-domain:3000")
    respx.get(
        "http://auth-domain:3000/internal/authorization/access/market/auth-user-5"
    ).mock(return_value=httpx.Response(200, content=b"not-json"))

    with pytest.raises(AuthorizationServiceUnavailable):
        await AuthAuthorizationService()._fetch_access("auth-user-5")


@pytest.mark.asyncio
@respx.mock
async def test_auth_payload_must_match_market_and_requested_subject(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_DOMAIN_SERVICE_URL", "http://auth-domain:3000")
    respx.get(
        "http://auth-domain:3000/internal/authorization/access/market/auth-user-6"
    ).mock(return_value=httpx.Response(200, json={
        "authUserId": "another-user",
        "applicationCode": "auth",
        "roles": ["owner"],
        "permissions": ["admin:manage"],
    }))

    with pytest.raises(AuthorizationServiceUnavailable):
        await AuthAuthorizationService()._fetch_access("auth-user-6")


def test_unprepared_user_never_falls_back_to_local_admin_or_roles():
    user = User(
        username="stale-local-admin",
        email="stale-local-admin@example.test",
        is_admin=True,
        is_active=True,
    )

    assert user.has_permission("plugin:review") is False
    assert user.get_all_permissions() == set()

    user.set_authorization_access(roles={"reviewer"}, permissions={"plugin:review"})
    assert user.has_permission("plugin:review") is True
    assert user.authorization_roles == ["reviewer"]
