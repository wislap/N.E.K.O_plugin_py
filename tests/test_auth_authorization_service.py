import httpx
import pytest
import respx
from fastapi import HTTPException

from app.core.config import settings
from app.core.security import PermissionChecker
from app.models.user import User
from app.models.permission import PermissionGroup
from app.services.auth_authorization_service import (
    AuthAuthorizationService,
    AuthorizationServiceUnavailable,
)
from app.services.permission_service import PermissionService


@pytest.mark.asyncio
@respx.mock
async def test_central_authorization_replaces_local_admin_wildcard(monkeypatch):
    monkeypatch.setattr(settings, "AUTHORIZATION_MODE", "central")
    monkeypatch.setattr(settings, "AUTH_DOMAIN_SERVICE_URL", "http://auth-domain:3000")
    respx.get(
        "http://auth-domain:3000/internal/authorization/access/market/auth-user-1"
    ).mock(return_value=httpx.Response(200, json={
        "authUserId": "auth-user-1",
        "applicationCode": "market",
        "roles": ["reviewer"],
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

    assert user.has_permission("plugin:review") is True
    assert user.has_permission("system:user") is False
    assert user.get_all_permissions() == {"plugin:review"}


@pytest.mark.asyncio
@respx.mock
async def test_permission_checker_fails_closed_when_central_authorization_is_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "AUTHORIZATION_MODE", "central")
    monkeypatch.setattr(settings, "AUTH_DOMAIN_SERVICE_URL", "http://auth-domain:3000")
    respx.get(
        "http://auth-domain:3000/internal/authorization/access/market/auth-user-2"
    ).mock(return_value=httpx.Response(503, json={"code": "unavailable"}))
    user = User(
        username="central-user-2",
        email="central2@example.test",
        auth_user_id="auth-user-2",
        is_admin=False,
        is_active=True,
    )

    with pytest.raises(HTTPException) as exc_info:
        await PermissionChecker("plugin:review")(user)

    assert exc_info.value.status_code == 503


@pytest.mark.asyncio
@respx.mock
async def test_shadow_mode_keeps_local_decision(monkeypatch, caplog):
    monkeypatch.setattr(settings, "AUTHORIZATION_MODE", "shadow")
    monkeypatch.setattr(settings, "AUTH_DOMAIN_SERVICE_URL", "http://auth-domain:3000")
    respx.get(
        "http://auth-domain:3000/internal/authorization/access/market/auth-user-3"
    ).mock(return_value=httpx.Response(200, json={
        "authUserId": "auth-user-3",
        "applicationCode": "market",
        "roles": [],
        "permissions": [],
    }))
    user = User(
        username="shadow-admin",
        email="shadow@example.test",
        auth_user_id="auth-user-3",
        is_admin=True,
        is_active=True,
    )

    await AuthAuthorizationService().prepare(user)

    assert user.has_permission("plugin:review") is True
    assert "Authorization shadow mismatch" in caplog.text


@pytest.mark.asyncio
@respx.mock
async def test_shadow_expands_local_admin_wildcard_before_comparison(monkeypatch, caplog):
    monkeypatch.setattr(settings, "AUTHORIZATION_MODE", "shadow")
    monkeypatch.setattr(settings, "AUTH_DOMAIN_SERVICE_URL", "http://auth-domain:3000")
    respx.get(
        "http://auth-domain:3000/internal/authorization/access/market/auth-user-4"
    ).mock(return_value=httpx.Response(200, json={
        "authUserId": "auth-user-4",
        "applicationCode": "market",
        "roles": ["market_owner"],
        "permissions": list(PermissionService.SYSTEM_PERMISSIONS),
    }))
    user = User(
        username="shadow-owner",
        email="shadow-owner@example.test",
        auth_user_id="auth-user-4",
        is_admin=True,
        is_active=True,
    )

    await AuthAuthorizationService().prepare(user)

    assert "Authorization shadow mismatch" not in caplog.text


@pytest.mark.asyncio
@respx.mock
async def test_invalid_central_payload_is_reported_as_service_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_DOMAIN_SERVICE_URL", "http://auth-domain:3000")
    respx.get(
        "http://auth-domain:3000/internal/authorization/access/market/auth-user-5"
    ).mock(return_value=httpx.Response(200, content=b"not-json"))

    with pytest.raises(AuthorizationServiceUnavailable):
        await AuthAuthorizationService()._fetch_permissions("auth-user-5")


def test_central_mode_never_falls_back_to_local_admin_levels():
    service = PermissionService()
    operator = User(
        username="stale-local-admin",
        email="stale-local-admin@example.test",
        is_admin=True,
        is_active=True,
    )
    operator.set_authorization_permissions(set())
    target = User(
        username="target",
        email="target@example.test",
        is_admin=False,
        is_active=True,
    )
    role = PermissionGroup(code="reviewer", name="Reviewer", level=1)

    assert service.can_manage_user(operator, target) is False
    assert service.can_manage_role(operator, role) is False
    with pytest.raises(PermissionError):
        service.assert_can_use_role_level(operator, 1)
    with pytest.raises(PermissionError):
        service.assert_can_grant_permissions(operator, ["plugin:review"])

    operator.set_authorization_permissions({"system:role"})
    assert service.can_manage_role(operator, role) is True
    service.assert_can_use_role_level(operator, 1)
    service.assert_can_grant_permissions(operator, ["plugin:review"])
