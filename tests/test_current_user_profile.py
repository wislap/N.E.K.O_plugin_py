from __future__ import annotations

import json

import pytest
import respx
from httpx import AsyncClient, Request, Response

from app.core.config import settings
from app.core.time import utc_now
from app.models import User


pytestmark = pytest.mark.asyncio


def configure_personalization(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AUTH_DOMAIN_SERVICE_URL", "http://auth-domain:3000")
    monkeypatch.setattr(settings, "AUTH_DOMAIN_MARKET_TOKEN", "auth-market-token")
    monkeypatch.setattr(settings, "COMMUNITY_SERVICE_URL", "http://community:8000")
    monkeypatch.setattr(settings, "PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN", "profile-token")


async def linked_user(db_session, *, username: str = "stale-username") -> User:
    user = User(
        username=username,
        email=f"{username}@example.com",
        display_name="Stale Display Name",
        avatar_url="https://stale.example/avatar.png",
        bio="stale bio",
        website="https://internal.example",
        auth_user_id="auth-user-1",
        ory_subject="kratos-identity-1",
        is_active=True,
        email_verified_at=None,
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    db_session.add(user)
    await db_session.commit()
    return user


def successful_auth_query(request: Request) -> Response:
    fields = json.loads(request.content)["fields"]
    values = {
        "state": "active",
        "username": "canonical-user",
        "email": "canonical@example.com",
        "email_verified": True,
    }
    return Response(
        200,
        json={
            "users": {"auth-user-1": {field: values[field] for field in fields}},
            "missing": [],
        },
    )


async def test_auth_me_projects_authoritative_profile_without_internal_ids(
    client: AsyncClient,
    db_session,
    monkeypatch,
):
    configure_personalization(monkeypatch)
    await linked_user(db_session)

    auth_field_sets: list[tuple[str, ...]] = []

    def auth_query(request: Request) -> Response:
        assert request.headers["x-auth-domain-token"] == "auth-market-token"
        payload = json.loads(request.content)
        assert payload["users"] == ["auth-user-1"]
        fields = tuple(payload["fields"])
        assert len(fields) <= 3
        auth_field_sets.append(fields)
        if fields == ("state", "username"):
            user_payload = {
                "state": "active",
                "username": "canonical-user",
            }
        elif fields == ("state", "email", "email_verified"):
            user_payload = {
                "state": "active",
                "email": "canonical@example.com",
                "email_verified": True,
            }
        else:
            raise AssertionError(f"unexpected Auth fields: {fields}")
        return Response(200, json={"users": {"auth-user-1": user_payload}, "missing": []})

    def profile_query(request: Request) -> Response:
        assert request.headers["x-profile-directory-token"] == "profile-token"
        assert json.loads(request.content) == {
            "auth_user_ids": ["auth-user-1"],
            "fields": ["display_name", "avatar_url", "bio"],
        }
        return Response(
            200,
            json={
                "profiles": {
                    "auth-user-1": {
                        "display_name": "Canonical Display Name",
                        "avatar_url": "https://cdn.example/avatar.png",
                        "bio": "Canonical bio",
                    }
                },
                "missing": [],
            },
        )

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(side_effect=auth_query)
        router.post("http://community:8000/api/v1/profile-directory/query").mock(side_effect=profile_query)

        response = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer test-ory-token:stale-username"},
        )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert auth_field_sets == [
        ("state", "username"),
        ("state", "email", "email_verified"),
    ]
    body = response.json()
    assert body["username"] == "canonical-user"
    assert body["email"] == "canonical@example.com"
    assert body["email_verified"] is True
    assert body["display_name"] == "Canonical Display Name"
    assert body["avatar_url"] == "https://cdn.example/avatar.png"
    assert body["bio"] == "Canonical bio"
    assert body["account_summary"]["market_user"]["username"] == "canonical-user"
    assert body["account_summary"]["market_user"]["display_name"] == "Canonical Display Name"
    assert body["account_summary"]["market_user"]["avatar_url"] == "https://cdn.example/avatar.png"
    assert "auth_user_id" not in body
    assert "ory_subject" not in body
    assert "website" not in body
    assert "plugin_count" not in body


async def test_auth_me_returns_503_instead_of_stale_profile_when_community_is_down(
    client: AsyncClient,
    db_session,
    monkeypatch,
):
    configure_personalization(monkeypatch)
    await linked_user(db_session)

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            side_effect=successful_auth_query,
        )
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(503, json={"detail": "unavailable"}),
        )
        response = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer test-ory-token:stale-username"},
        )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": "community_personalization_unavailable"}
    assert "Stale Display Name" not in response.text


async def test_auth_me_returns_auth_identity_with_empty_profile_when_community_is_disabled(
    client: AsyncClient,
    db_session,
    monkeypatch,
):
    configure_personalization(monkeypatch)
    monkeypatch.setattr(settings, "COMMUNITY_SERVICE_URL", "")
    monkeypatch.setattr(settings, "PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN", "")
    await linked_user(db_session)

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            side_effect=successful_auth_query,
        )
        response = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer test-ory-token:stale-username"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["username"] == "canonical-user"
    assert body["email"] == "canonical@example.com"
    assert body["email_verified"] is True
    assert body["display_name"] is None
    assert body["avatar_url"] is None
    assert body["bio"] is None
    assert body["account_summary"]["market_user"]["display_name"] is None
    assert body["account_summary"]["market_user"]["avatar_url"] is None
    assert "Stale Display Name" not in response.text


async def test_auth_me_rejects_null_profile_as_malformed_upstream_data(
    client: AsyncClient,
    db_session,
    monkeypatch,
):
    configure_personalization(monkeypatch)
    await linked_user(db_session)

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            side_effect=successful_auth_query,
        )
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(
                200,
                json={"profiles": {"auth-user-1": None}, "missing": []},
            ),
        )
        response = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer test-ory-token:stale-username"},
        )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": "community_personalization_unavailable"}


async def test_auth_me_fails_closed_when_auth_state_changes_between_projections(
    client: AsyncClient,
    db_session,
    monkeypatch,
):
    configure_personalization(monkeypatch)
    await linked_user(db_session)

    def changing_auth_query(request: Request) -> Response:
        fields = json.loads(request.content)["fields"]
        if fields == ["state", "username"]:
            projection = {"state": "active", "username": "canonical-user"}
        else:
            projection = {
                "state": "disabled",
                "email": "canonical@example.com",
                "email_verified": True,
            }
        return Response(
            200,
            json={"users": {"auth-user-1": projection}, "missing": []},
        )

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            side_effect=changing_auth_query,
        )
        response = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer test-ory-token:stale-username"},
        )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": "auth_personalization_unavailable"}


async def test_auth_me_maps_malformed_auth_email_to_source_unavailable(
    client: AsyncClient,
    db_session,
    monkeypatch,
):
    configure_personalization(monkeypatch)
    await linked_user(db_session)

    def malformed_auth_query(request: Request) -> Response:
        fields = json.loads(request.content)["fields"]
        values = {
            "state": "active",
            "username": "canonical-user",
            "email": "not-an-email",
            "email_verified": True,
        }
        return Response(
            200,
            json={
                "users": {
                    "auth-user-1": {field: values[field] for field in fields},
                },
                "missing": [],
            },
        )

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            side_effect=malformed_auth_query,
        )
        response = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer test-ory-token:stale-username"},
        )

    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": "auth_personalization_unavailable"}


async def test_auth_me_preserves_legacy_unlinked_user_without_upstream_calls(
    client: AsyncClient,
    db_session,
):
    user = User(
        username="legacy-user",
        email="legacy@example.com",
        display_name="Legacy Display",
        avatar_url="https://legacy.example/avatar.png",
        bio="Legacy bio",
        website="https://internal.example",
        ory_subject="test:legacy-user",
        is_active=True,
        email_verified_at=utc_now(),
    )
    db_session.add(user)
    await db_session.commit()

    with respx.mock(assert_all_called=True):
        response = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer test-ory-token:legacy-user"},
        )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["username"] == "legacy-user"
    assert body["display_name"] == "Legacy Display"
    assert body["bio"] == "Legacy bio"
    assert "auth_user_id" not in body
    assert "ory_subject" not in body
    assert "website" not in body


async def test_auth_me_unauthorized_response_is_not_cacheable(client: AsyncClient):
    response = await client.get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


async def test_auth_me_treats_missing_community_profile_as_unset_fields(
    client: AsyncClient,
    db_session,
    monkeypatch,
):
    configure_personalization(monkeypatch)
    await linked_user(db_session)

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            side_effect=successful_auth_query,
        )
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(
                200,
                json={"profiles": {}, "missing": ["auth-user-1"]},
            ),
        )
        response = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer test-ory-token:stale-username"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["display_name"] is None
    assert body["avatar_url"] is None
    assert body["bio"] is None
    assert "Stale Display Name" not in response.text


async def test_auth_me_rejects_disabled_auth_user_without_querying_community(
    client: AsyncClient,
    db_session,
    monkeypatch,
):
    configure_personalization(monkeypatch)
    await linked_user(db_session)

    def disabled_auth_query(request: Request) -> Response:
        fields = json.loads(request.content)["fields"]
        values = {
            "state": "disabled",
            "username": "canonical-user",
            "email": "canonical@example.com",
            "email_verified": True,
        }
        return Response(
            200,
            json={
                "users": {
                    "auth-user-1": {field: values[field] for field in fields},
                },
                "missing": [],
            },
        )

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            side_effect=disabled_auth_query,
        )
        response = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer test-ory-token:stale-username"},
        )

    assert response.status_code == 403
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": "auth_user_disabled"}
