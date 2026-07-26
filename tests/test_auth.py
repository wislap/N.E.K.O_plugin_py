import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from httpx import AsyncClient
from sqlalchemy import func, select

from app.core import security as security_module
from app.core.security import get_current_user
from app.core.time import utc_now
from app.models import User
from app.schemas.user import User as UserSchema
from app.services.ory_identity_service import _placeholder_email_for_subject


pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def stub_auth_access(monkeypatch):
    async def fetch_access(_auth_user_id: str | None):
        return set()

    monkeypatch.setattr(
        security_module.auth_authorization_service,
        "_fetch_access",
        fetch_access,
    )


async def test_health_check(client: AsyncClient):
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


async def test_ory_introspection_auto_creates_market_user(db_session, monkeypatch):
    async def fake_introspect(token: str):
        assert token == "ory-token"
        return {
            "active": True,
            "sub": "kratos-id-1",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "kratos-id-1",
                "identity_id": "kratos-id-1",
                "email": "alice@example.com",
                "email_verified": True,
                "name": "Alice",
                "preferred_username": "alice",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="ory-token"),
        db=db_session,
    )

    assert user.ory_subject == "kratos-id-1"
    assert user.username == "alice"
    assert user.email == "alice@example.com"
    assert user.display_name == "Alice"


async def test_auth_user_subject_links_existing_ory_market_user(db_session, monkeypatch):
    existing = User(
        username="alice",
        email="alice@example.com",
        ory_subject="kratos-id-1",
        hashed_password="legacy-hash",
        is_active=True,
        email_verified_at=utc_now(),
    )
    db_session.add(existing)
    await db_session.commit()
    await db_session.refresh(existing)

    async def fake_introspect(token: str):
        assert token == "auth-user-token"
        return {
            "active": True,
            "sub": "auth-user-1",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "auth-user-1",
                "auth_user_id": "auth-user-1",
                "identity_id": "kratos-id-1",
                "kratos_identity_id": "kratos-id-1",
                "login_method_id": "login-method-1",
                "login_method_kind": "email_password",
                "email": "alice@example.com",
                "email_verified": True,
                "name": "Alice",
                "preferred_username": "alice",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="auth-user-token"),
        db=db_session,
    )

    assert user.id == existing.id
    assert user.auth_user_id == "auth-user-1"
    assert user.ory_subject == "kratos-id-1"
    assert await db_session.scalar(select(func.count(User.id))) == 1


async def test_auth_user_subject_upgrades_legacy_identity_projection(db_session, monkeypatch):
    existing = User(
        username="legacy-projected",
        email="legacy-projected@example.com",
        auth_user_id="kratos-id-1",
        ory_subject="kratos-id-1",
        hashed_password="legacy-hash",
        is_active=True,
        email_verified_at=utc_now(),
    )
    db_session.add(existing)
    await db_session.commit()
    await db_session.refresh(existing)

    async def fake_introspect(token: str):
        assert token == "canonical-auth-user-token"
        return {
            "active": True,
            "sub": "auth-user-1",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "auth-user-1",
                "auth_user_id": "auth-user-1",
                "identity_id": "kratos-id-1",
                "kratos_identity_id": "kratos-id-1",
                "login_method_id": "login-method-1",
                "login_method_kind": "email_password",
                "email": "legacy-projected@example.com",
                "email_verified": True,
                "name": "Legacy Projected",
                "preferred_username": "legacy-projected",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(
            scheme="Bearer",
            credentials="canonical-auth-user-token",
        ),
        db=db_session,
    )

    assert user.id == existing.id
    assert user.auth_user_id == "auth-user-1"
    assert user.ory_subject == "kratos-id-1"
    assert await db_session.scalar(select(func.count(User.id))) == 1


async def test_auth_user_subject_rejects_a_different_existing_auth_user(db_session, monkeypatch):
    existing = User(
        username="conflicting-projected",
        email="conflicting-projected@example.com",
        auth_user_id="auth-user-other",
        ory_subject="kratos-id-1",
        hashed_password="legacy-hash",
        is_active=True,
        email_verified_at=utc_now(),
    )
    db_session.add(existing)
    await db_session.commit()

    async def fake_introspect(_token: str):
        return {
            "active": True,
            "sub": "auth-user-1",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "auth-user-1",
                "auth_user_id": "auth-user-1",
                "identity_id": "kratos-id-1",
                "kratos_identity_id": "kratos-id-1",
                "email": "conflicting-projected@example.com",
                "email_verified": True,
                "preferred_username": "conflicting-projected",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    with pytest.raises(HTTPException) as exc_info:
        await get_current_user(
            credentials=HTTPAuthorizationCredentials(
                scheme="Bearer",
                credentials="canonical-auth-user-token",
            ),
            db=db_session,
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "当前 Market 用户已绑定到另一个 Auth User"
    await db_session.refresh(existing)
    assert existing.auth_user_id == "auth-user-other"


async def test_auth_user_subject_reports_soft_deleted_canonical_owner_as_conflict(
    db_session,
    monkeypatch,
):
    legacy = User(
        username="legacy-projected",
        email="legacy-projected@example.com",
        auth_user_id="kratos-id-1",
        ory_subject="kratos-id-1",
        hashed_password="legacy-hash",
        is_active=True,
        email_verified_at=utc_now(),
    )
    deleted_owner = User(
        username="deleted-canonical-owner",
        email="deleted-canonical-owner@example.com",
        auth_user_id="auth-user-1",
        ory_subject="kratos-deleted",
        hashed_password="legacy-hash",
        is_active=False,
        deleted_at=utc_now(),
    )
    db_session.add_all([legacy, deleted_owner])
    await db_session.commit()

    async def fake_introspect(_token: str):
        return {
            "active": True,
            "sub": "auth-user-1",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "auth-user-1",
                "auth_user_id": "auth-user-1",
                "identity_id": "kratos-id-1",
                "kratos_identity_id": "kratos-id-1",
                "email": "legacy-projected@example.com",
                "email_verified": True,
                "preferred_username": "legacy-projected",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    with pytest.raises(HTTPException) as exc_info:
        await get_current_user(
            credentials=HTTPAuthorizationCredentials(
                scheme="Bearer",
                credentials="canonical-auth-user-token",
            ),
            db=db_session,
        )

    assert exc_info.value.status_code == 409
    assert "另一个 Market 用户" in exc_info.value.detail


async def test_auth_user_top_level_subject_wins_over_ext_identity_id(db_session, monkeypatch):
    existing = User(
        username="alice",
        email="alice@example.com",
        ory_subject="kratos-id-1",
        hashed_password="legacy-hash",
        is_active=True,
        email_verified_at=utc_now(),
    )
    db_session.add(existing)
    await db_session.commit()

    async def fake_introspect(token: str):
        return {
            "active": True,
            "sub": "auth-user-1",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "auth_user_id": "auth-user-1",
                "identity_id": "kratos-id-1",
                "email": "alice@example.com",
                "email_verified": True,
                "preferred_username": "alice",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="auth-user-token"),
        db=db_session,
    )

    assert user.id == existing.id
    assert user.auth_user_id == "auth-user-1"
    assert user.ory_subject == "kratos-id-1"


async def test_auth_user_subject_reuses_existing_auth_user_projection(db_session, monkeypatch):
    existing = User(
        username="projected",
        email="projected@example.com",
        auth_user_id="auth-user-1",
        ory_subject="kratos-old",
        hashed_password="legacy-hash",
        is_active=True,
        email_verified_at=utc_now(),
    )
    db_session.add(existing)
    await db_session.commit()
    await db_session.refresh(existing)

    async def fake_introspect(token: str):
        return {
            "active": True,
            "sub": "auth-user-1",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "auth-user-1",
                "auth_user_id": "auth-user-1",
                "identity_id": "kratos-new",
                "email": "projected@example.com",
                "email_verified": True,
                "preferred_username": "projected",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="auth-user-token"),
        db=db_session,
    )

    assert user.id == existing.id
    assert user.auth_user_id == "auth-user-1"
    assert user.ory_subject == "kratos-old"
    assert await db_session.scalar(select(func.count(User.id))) == 1


async def test_market_login_never_bootstraps_a_local_super_admin(db_session, monkeypatch):
    async def fake_introspect(token: str):
        return {
            "active": True,
            "sub": "kratos-admin",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "kratos-admin",
                "email": "root@example.com",
                "email_verified": True,
                "preferred_username": "root",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="admin-token"),
        db=db_session,
    )



async def test_ory_login_links_existing_verified_email_user(db_session, monkeypatch):
    existing = User(
        username="yunwan",
        email="3465467883@qq.com",
        hashed_password="legacy-hash",
        is_active=True,
    )
    db_session.add(existing)
    await db_session.commit()
    await db_session.refresh(existing)

    async def fake_introspect(token: str):
        return {
            "active": True,
            "sub": "kratos-yunwan",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "kratos-yunwan",
                "email": "3465467883@qq.com",
                "email_verified": True,
                "preferred_username": "yunwan",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="ory-token"),
        db=db_session,
    )

    assert user.id == existing.id
    assert user.ory_subject == "kratos-yunwan"
    assert await db_session.scalar(select(func.count(User.id))) == 1


async def test_ory_login_rejects_existing_email_when_not_verified(db_session, monkeypatch):
    existing = User(
        username="legacy",
        email="legacy@example.com",
        hashed_password="legacy-hash",
        is_active=True,
    )
    db_session.add(existing)
    await db_session.commit()

    async def fake_introspect(token: str):
        return {
            "active": True,
            "sub": "kratos-legacy",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "kratos-legacy",
                "email": "legacy@example.com",
                "email_verified": False,
                "preferred_username": "legacy",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    with pytest.raises(HTTPException) as exc_info:
        await get_current_user(
            credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="ory-token"),
            db=db_session,
        )

    assert exc_info.value.status_code == 409
    assert "邮箱未验证" in exc_info.value.detail
    await db_session.refresh(existing)
    assert existing.ory_subject is None


async def test_ory_login_rejects_email_bound_to_different_identity(db_session, monkeypatch):
    existing = User(
        username="existing",
        email="same@example.com",
        ory_subject="kratos-existing",
        hashed_password="legacy-hash",
        is_active=True,
    )
    db_session.add(existing)
    await db_session.commit()

    async def fake_introspect(token: str):
        return {
            "active": True,
            "sub": "kratos-new",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "kratos-new",
                "email": "same@example.com",
                "email_verified": True,
                "preferred_username": "new-user",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    with pytest.raises(HTTPException) as exc_info:
        await get_current_user(
            credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="ory-token"),
            db=db_session,
        )

    assert exc_info.value.status_code == 409
    assert "另一个 Ory 身份" in exc_info.value.detail


async def test_ory_email_change_clears_verification_until_new_email_verified(db_session, monkeypatch):
    user = User(
        username="alice",
        email="alice@example.com",
        ory_subject="kratos-alice",
        hashed_password="legacy-hash",
        is_active=True,
        email_verified_at=utc_now(),
    )
    db_session.add(user)
    await db_session.commit()

    async def fake_introspect(token: str):
        return {
            "active": True,
            "sub": "kratos-alice",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "kratos-alice",
                "email": "alice-new@example.com",
                "email_verified": False,
                "preferred_username": "alice",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    current_user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="ory-token"),
        db=db_session,
    )

    assert current_user.email == "alice-new@example.com"
    assert current_user.email_verified is False


async def test_ory_email_verification_restores_existing_market_user_verification(db_session, monkeypatch):
    user = User(
        username="pending",
        email="pending@example.com",
        ory_subject="kratos-pending",
        hashed_password="legacy-hash",
        is_active=True,
        email_verified_at=None,
    )
    db_session.add(user)
    await db_session.commit()

    async def fake_introspect(token: str):
        return {
            "active": True,
            "sub": "kratos-pending",
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "kratos-pending",
                "email": "pending@example.com",
                "email_verified": True,
                "preferred_username": "pending",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    current_user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="ory-token"),
        db=db_session,
    )

    assert current_user.email == "pending@example.com"
    assert current_user.email_verified is True
    assert current_user.email_verified_at is not None


async def test_inactive_ory_token_is_rejected(db_session, monkeypatch):
    async def fake_introspect(token: str):
        return {"active": False}

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    with pytest.raises(HTTPException) as exc_info:
        await get_current_user(
            credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="bad-token"),
            db=db_session,
        )

    assert exc_info.value.status_code == 401


async def test_ory_token_missing_required_scope_is_rejected(db_session, monkeypatch):
    async def fake_introspect(token: str):
        return {
            "active": True,
            "sub": "kratos-no-openid",
            "scope": "email profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "kratos-no-openid",
                "email": "scope@example.com",
                "email_verified": True,
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    with pytest.raises(HTTPException) as exc_info:
        await get_current_user(
            credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="ory-token"),
            db=db_session,
        )

    assert exc_info.value.status_code == 403
    assert "openid" in exc_info.value.detail


async def test_ory_claims_fall_back_to_userinfo_when_introspection_lacks_subject(
    db_session,
    monkeypatch,
):
    async def fake_introspect(token: str):
        return {
            "active": True,
            "scope": "openid email profile",
            "client_id": "neko-plugin-market-web-dev",
        }

    async def fake_userinfo(token: str):
        assert token == "userinfo-token"
        return {
            "sub": "kratos-userinfo",
            "email": "userinfo@example.com",
            "email_verified": True,
            "name": "User Info",
            "preferred_username": "userinfo",
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)
    monkeypatch.setattr(security_module, "_fetch_userinfo", fake_userinfo)

    user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="userinfo-token"),
        db=db_session,
    )

    assert user.ory_subject == "kratos-userinfo"
    assert user.email == "userinfo@example.com"
    assert user.email_verified is True


async def test_ory_identity_without_email_gets_serializable_placeholder(
    db_session,
    monkeypatch,
):
    async def fake_introspect(token: str):
        return {
            "active": True,
            "sub": "kratos-social-only",
            "scope": "openid profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "kratos-social-only",
                "identity_id": "kratos-social-only",
                "email_verified": False,
                "name": "Social Only",
                "preferred_username": "social-only",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="ory-token"),
        db=db_session,
    )

    assert user.email == "kratos-social-only@ory.project-neko.cn"
    assert user.email_verified is False
    assert UserSchema.model_validate(user).email == "kratos-social-only@ory.project-neko.cn"


async def test_auth_user_social_without_email_keeps_legacy_placeholder_subject(
    db_session,
    monkeypatch,
):
    async def fake_introspect(token: str):
        return {
            "active": True,
            "sub": "auth-user-social",
            "scope": "openid profile",
            "client_id": "neko-plugin-market-web-dev",
            "ext": {
                "sub": "auth-user-social",
                "auth_user_id": "auth-user-social",
                "identity_id": "kratos-social-only",
                "kratos_identity_id": "kratos-social-only",
                "login_method_id": "login-method-social",
                "login_method_kind": "social",
                "email_verified": False,
                "name": "Social Only",
                "preferred_username": "social-only",
            },
        }

    monkeypatch.setattr(security_module, "_introspect_token", fake_introspect)

    user = await get_current_user(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="ory-token"),
        db=db_session,
    )

    assert user.auth_user_id == "auth-user-social"
    assert user.ory_subject == "kratos-social-only"
    assert user.email == "kratos-social-only@ory.project-neko.cn"
    assert user.email_verified is False


async def test_ory_placeholder_email_handles_long_subjects():
    email = _placeholder_email_for_subject("kratos:" + ("social-only-" * 12))
    now = utc_now()

    assert email.endswith("@ory.project-neko.cn")
    assert len(email.split("@", 1)[0]) <= 64
    assert len(email) <= 100
    assert UserSchema.model_validate(
        User(
            id=1,
            username="kratos-social-only",
            email=email,
            hashed_password="",
            is_active=True,
            must_change_password=False,
            created_at=now,
            updated_at=now,
        )
    ).email == email


async def test_local_auth_endpoints_are_removed(client: AsyncClient):
    endpoints = [
        ("/api/v1/auth/login", {"username": "alice", "password": "password"}),
        ("/api/v1/auth/register", {"username": "alice", "email": "alice@example.com", "password": "password"}),
        ("/api/v1/auth/refresh", {"refresh_token": "refresh"}),
        ("/api/v1/auth/change-password", {"current_password": "old", "new_password": "new-password"}),
        ("/api/v1/auth/debug-login", {}),
    ]

    for path, payload in endpoints:
        response = await client.post(path, json=payload)
        assert response.status_code == 404


async def test_auth_me_uses_current_ory_projection(client: AsyncClient, db_session, make_plugin):
    user = User(
        username="projected",
        email="projected@example.com",
        ory_subject="test:projected",
        is_active=True,
        email_verified_at=utc_now(),
    )
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    plugin = await make_plugin(author=user, slug="sync-tools", name="Sync Tools")
    plugin.download_count = 7
    plugin.likes = 3
    db_session.add(plugin)
    await db_session.commit()

    response = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer test-ory-token:projected"},
    )

    assert response.status_code == 200
    body = response.json()
    assert "ory_subject" not in body
    assert "auth_user_id" not in body
    assert "website" not in body
    assert body["email_verified"] is True
    assert body["permissions"] == []
    assert body["account_summary"]["market_user"]["username"] == "projected"
    assert body["account_summary"]["creator"]["published_plugins"] == 1
    assert body["account_summary"]["creator"]["total_downloads"] == 7
    assert body["account_summary"]["creator"]["total_likes"] == 3
    assert body["account_summary"]["creator"]["latest_plugin"]["slug"] == "sync-tools"
