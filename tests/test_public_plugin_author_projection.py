from __future__ import annotations

import json
import logging

import pytest
import respx
import httpx
from httpx import Request, Response

from app.core.config import settings
from app.models import User


pytestmark = pytest.mark.asyncio

AUTH_USER_ID = "e80738f3-3681-4e1a-a171-b3d6288c437d"


def configure_author_sources(monkeypatch) -> None:
    monkeypatch.setattr(settings, "AUTH_DOMAIN_SERVICE_URL", "http://auth-domain:3000")
    monkeypatch.setattr(settings, "AUTH_DOMAIN_MARKET_TOKEN", "auth-market-token")
    monkeypatch.setattr(settings, "COMMUNITY_SERVICE_URL", "http://community:8000")
    monkeypatch.setattr(settings, "PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN", "profile-token")


async def test_public_plugin_list_projects_batch_author_instead_of_uuid(
    client,
    db_session,
    make_plugin,
    monkeypatch,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username=AUTH_USER_ID,
        email="projected-author@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-projected-author",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="projected-author-one", name="Projected One")
    await make_plugin(author=author, slug="projected-author-two", name="Projected Two")

    def auth_query(request: Request) -> Response:
        assert request.headers["x-auth-domain-token"] == "auth-market-token"
        assert json.loads(request.content) == {
            "users": [AUTH_USER_ID],
            "fields": ["state", "username"],
        }
        return Response(
            200,
            json={
                "users": {
                    AUTH_USER_ID: {
                        "state": "active",
                        "username": "StarrySerendipity",
                    }
                },
                "missing": [],
            },
        )

    def community_query(request: Request) -> Response:
        assert request.headers["x-profile-directory-token"] == "profile-token"
        assert json.loads(request.content) == {
            "auth_user_ids": [AUTH_USER_ID],
            "fields": ["display_name", "avatar_url"],
        }
        return Response(
            200,
            json={
                "profiles": {
                    AUTH_USER_ID: {
                        "display_name": "猫娘",
                        "avatar_url": "https://community.example/avatar.webp",
                    }
                },
                "missing": [],
            },
        )

    with respx.mock(assert_all_called=True) as router:
        auth_route = router.post(
            "http://auth-domain:3000/internal/identity/query"
        ).mock(side_effect=auth_query)
        community_route = router.post(
            "http://community:8000/api/v1/profile-directory/query"
        ).mock(side_effect=community_query)
        response = await client.get("/api/v1/plugins", params={"page_size": 100})

    assert response.status_code == 200
    items = response.json()["items"]
    projected = [item for item in items if item["author_id"] == author.id]
    assert len(projected) == 2
    assert auth_route.call_count == 1
    assert community_route.call_count == 1
    assert all(item["author_name"] == "猫娘" for item in projected)
    assert all(
        item["author"]
        == {
            "id": author.id,
            "username": "StarrySerendipity",
            "display_name": "猫娘",
            "avatar_url": "https://community.example/avatar.webp",
        }
        for item in projected
    )
    assert AUTH_USER_ID not in response.text


async def test_public_author_profile_uses_the_same_authoritative_projection(
    client,
    db_session,
    make_plugin,
    monkeypatch,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username=AUTH_USER_ID,
        email="profile-author@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-profile-author",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="profile-author", name="Profile Author")

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            return_value=Response(
                200,
                json={
                    "users": {
                        AUTH_USER_ID: {
                            "state": "active",
                            "username": "StarrySerendipity",
                        }
                    },
                    "missing": [],
                },
            )
        )
        def profile_query(request: Request) -> Response:
            assert json.loads(request.content)["fields"] == [
                "display_name",
                "avatar_url",
                "bio",
            ]
            return Response(
                200,
                json={
                    "profiles": {
                        AUTH_USER_ID: {
                            "display_name": "猫娘",
                            "avatar_url": "https://community.example/avatar.webp",
                            "bio": "Community bio",
                        }
                    },
                    "missing": [],
                },
            )

        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            side_effect=profile_query
        )
        response = await client.get(f"/api/v1/authors/{author.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["username"] == "StarrySerendipity"
    assert body["display_name"] == "猫娘"
    assert body["avatar_url"] == "https://community.example/avatar.webp"
    assert body["bio"] == "Community bio"
    assert AUTH_USER_ID not in response.text


async def test_public_plugin_list_degrades_without_exposing_uuid(
    client,
    db_session,
    make_plugin,
    monkeypatch,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username=AUTH_USER_ID,
        email="unavailable-author@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-unavailable-author",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="unavailable-author", name="Unavailable Author")

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            return_value=Response(503)
        )
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(503)
        )
        response = await client.get("/api/v1/plugins")

    assert response.status_code == 200
    item = next(
        item for item in response.json()["items"] if item["author_id"] == author.id
    )
    assert item["author_name"] == "未知作者"
    assert item["author"]["username"] == "未知作者"
    assert AUTH_USER_ID not in response.text


async def test_public_plugin_list_keeps_safe_local_username_when_sources_are_down(
    client,
    db_session,
    make_plugin,
    monkeypatch,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username="last-known-good",
        display_name="Stale Display Name",
        avatar_url="https://stale.example/avatar.png",
        email="last-known-good@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-last-known-good",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="safe-fallback", name="Safe Fallback")

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            return_value=Response(503)
        )
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(503)
        )
        response = await client.get("/api/v1/plugins")

    item = next(
        item for item in response.json()["items"] if item["author_id"] == author.id
    )
    assert item["author_name"] == "last-known-good"
    assert item["author"]["display_name"] is None
    assert item["author"]["avatar_url"] is None
    assert "Stale Display Name" not in response.text
    assert "stale.example" not in response.text


async def test_public_plugin_author_hides_disabled_auth_user(
    client,
    db_session,
    make_plugin,
    monkeypatch,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username="stale-public-name",
        display_name="Stale Display Name",
        avatar_url="https://stale.example/avatar.png",
        bio="Stale biography",
        website="https://stale.example/profile",
        email="disabled-author@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-disabled-author",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="disabled-author", name="Disabled Author")

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            return_value=Response(
                200,
                json={
                    "users": {
                        AUTH_USER_ID: {
                            "state": "disabled",
                            "username": "canonical-disabled",
                        }
                    },
                    "missing": [],
                },
            )
        )
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(
                200,
                json={
                    "profiles": {
                        AUTH_USER_ID: {
                            "display_name": "Disabled Display",
                            "avatar_url": "https://community.example/disabled.webp",
                        }
                    },
                    "missing": [],
                },
            )
        )
        response = await client.get("/api/v1/plugins")
        profile_response = await client.get(f"/api/v1/authors/{author.id}")

    item = next(
        item for item in response.json()["items"] if item["author_id"] == author.id
    )
    assert item["author_name"] == "未知作者"
    assert item["author"]["display_name"] is None
    assert item["author"]["avatar_url"] is None
    assert "canonical-disabled" not in response.text
    assert "Stale Display Name" not in response.text

    profile = profile_response.json()
    assert profile["bio"] is None
    assert profile["website"] is None


async def test_public_plugin_author_respects_authoritative_community_missing(
    client,
    db_session,
    make_plugin,
    monkeypatch,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username="stale-username",
        display_name="Stale Display Name",
        avatar_url="https://stale.example/avatar.png",
        bio="Stale biography",
        email="missing-profile@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-missing-profile",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="missing-profile", name="Missing Profile")

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            return_value=Response(
                200,
                json={
                    "users": {
                        AUTH_USER_ID: {
                            "state": "active",
                            "username": "canonical-user",
                        }
                    },
                    "missing": [],
                },
            )
        )
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(
                200,
                json={"profiles": {}, "missing": [AUTH_USER_ID]},
            )
        )
        response = await client.get("/api/v1/plugins")
        profile_response = await client.get(f"/api/v1/authors/{author.id}")

    item = next(
        item for item in response.json()["items"] if item["author_id"] == author.id
    )
    assert item["author_name"] == "canonical-user"
    assert item["author"]["display_name"] is None
    assert item["author"]["avatar_url"] is None
    assert "Stale Display Name" not in response.text
    assert "stale.example" not in response.text
    assert profile_response.json()["bio"] is None


async def test_public_author_hides_profile_when_auth_identity_is_missing(
    client,
    db_session,
    make_plugin,
    monkeypatch,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username="stale-user",
        display_name="Stale Display",
        avatar_url="https://stale.example/avatar.png",
        bio="Stale biography",
        website="https://stale.example/profile",
        email="auth-missing@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-auth-missing",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="auth-missing", name="Auth Missing")

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            return_value=Response(
                200,
                json={"users": {}, "missing": [AUTH_USER_ID]},
            )
        )
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(
                200,
                json={"profiles": {}, "missing": [AUTH_USER_ID]},
            )
        )
        response = await client.get(f"/api/v1/authors/{author.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["username"] == "未知作者"
    assert body["display_name"] is None
    assert body["avatar_url"] is None
    assert body["bio"] is None
    assert body["website"] is None
    assert "stale.example" not in response.text


async def test_public_plugin_author_uses_auth_when_community_is_disabled(
    client,
    db_session,
    make_plugin,
    monkeypatch,
) -> None:
    configure_author_sources(monkeypatch)
    monkeypatch.setattr(settings, "COMMUNITY_SERVICE_URL", "")
    monkeypatch.setattr(settings, "PROFILE_DIRECTORY_MARKET_SERVICE_TOKEN", "")
    author = User(
        username=AUTH_USER_ID,
        email="auth-only-author@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-auth-only-author",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="auth-only-author", name="Auth Only Author")

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            return_value=Response(
                200,
                json={
                    "users": {
                        AUTH_USER_ID: {
                            "state": "active",
                            "username": "canonical-auth-only",
                        }
                    },
                    "missing": [],
                },
            )
        )
        response = await client.get("/api/v1/plugins")

    item = next(
        item for item in response.json()["items"] if item["author_id"] == author.id
    )
    assert item["author_name"] == "canonical-auth-only"
    assert item["author"]["username"] == "canonical-auth-only"
    assert AUTH_USER_ID not in response.text


async def test_public_plugin_list_anonymizes_market_deactivated_author(
    client,
    db_session,
    make_plugin,
) -> None:
    author = User(
        username="deactivated-author",
        display_name="Deactivated Display",
        avatar_url="https://deactivated.example/avatar.png",
        email="deactivated-author@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-deactivated-author",
        hashed_password="",
        is_active=False,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(
        author=author,
        slug="market-deactivated-author",
        name="Market Deactivated Author",
    )

    with respx.mock(assert_all_called=True):
        response = await client.get("/api/v1/plugins")
        profile_response = await client.get(f"/api/v1/authors/{author.id}")

    item = next(
        item for item in response.json()["items"] if item["author_id"] == author.id
    )
    assert item["author_name"] == "未知作者"
    assert item["author"]["username"] == "未知作者"
    assert item["author"]["display_name"] is None
    assert item["author"]["avatar_url"] is None
    assert profile_response.status_code == 404
    assert "\"username\":\"deactivated-author\"" not in response.text
    assert "Deactivated Display" not in response.text


async def test_public_plugin_list_ignores_community_profile_when_auth_is_down(
    client,
    db_session,
    make_plugin,
    monkeypatch,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username="safe-local-name",
        display_name="Stale Local Display",
        email="auth-down-community-up@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-auth-down-community-up",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(
        author=author,
        slug="auth-down-community-up",
        name="Auth Down Community Up",
    )

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            return_value=Response(503)
        )
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(
                200,
                json={
                    "profiles": {
                        AUTH_USER_ID: {
                            "display_name": "Community Must Not Leak",
                            "avatar_url": "https://community.example/must-not-leak.webp",
                        }
                    },
                    "missing": [],
                },
            )
        )
        response = await client.get("/api/v1/plugins")

    item = next(
        item for item in response.json()["items"] if item["author_id"] == author.id
    )
    assert item["author_name"] == "safe-local-name"
    assert item["author"]["display_name"] is None
    assert item["author"]["avatar_url"] is None
    assert "Community Must Not Leak" not in response.text
    assert "must-not-leak.webp" not in response.text


async def test_public_plugin_author_filter_uses_stable_author_id(
    client,
    db_session,
    make_plugin,
) -> None:
    author = User(
        username="current-market-name",
        email="renamed-author@example.com",
        ory_subject="test:renamed-author",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    plugin = await make_plugin(
        author=author,
        slug="renamed-author-plugin",
        name="Renamed Author Plugin",
    )
    plugin.author_name = "stale-plugin-snapshot"
    await db_session.commit()

    response = await client.get(
        "/api/v1/plugins",
        params={"author_id": author.id},
    )

    assert response.status_code == 200
    assert [item["slug"] for item in response.json()["items"]] == [
        "renamed-author-plugin"
    ]

    legacy_response = await client.get(
        "/api/v1/plugins",
        params={"author": "stale-plugin-snapshot"},
    )
    assert [item["slug"] for item in legacy_response.json()["items"]] == [
        "renamed-author-plugin"
    ]


async def test_public_plugin_projection_reuses_short_lived_batch_result(
    client,
    db_session,
    make_plugin,
    monkeypatch,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username="cached-local-name",
        email="cached-author@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-cached-author",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="cached-author", name="Cached Author")

    with respx.mock(assert_all_called=True) as router:
        auth_route = router.post(
            "http://auth-domain:3000/internal/identity/query"
        ).mock(
            return_value=Response(
                200,
                json={
                    "users": {
                        AUTH_USER_ID: {
                            "state": "active",
                            "username": "canonical-cached-author",
                        }
                    },
                    "missing": [],
                },
            )
        )
        community_route = router.post(
            "http://community:8000/api/v1/profile-directory/query"
        ).mock(
            return_value=Response(
                200,
                json={
                    "profiles": {
                        AUTH_USER_ID: {
                            "display_name": "Cached Display",
                            "avatar_url": None,
                        }
                    },
                    "missing": [],
                },
            )
        )

        first = await client.get("/api/v1/plugins")
        second = await client.get("/api/v1/plugins")

    assert first.status_code == second.status_code == 200
    # Auth lifecycle state is always checked fresh; only public profile fields
    # use the short cache so a disabled account is never kept visible by TTL.
    assert auth_route.call_count == 2
    assert community_route.call_count == 1


async def test_public_plugin_projection_logs_source_without_sensitive_payload(
    client,
    db_session,
    make_plugin,
    monkeypatch,
    caplog,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username="safe-log-name",
        email="projection-log@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-projection-log",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="projection-log", name="Projection Log")

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            return_value=Response(401, json={"detail": "secret upstream body"})
        )
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(
                200,
                json={"profiles": {}, "missing": [AUTH_USER_ID]},
            )
        )
        response = await client.get("/api/v1/plugins")

    assert response.status_code == 200
    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "source=auth" in messages
    assert "reason=http_401" in messages
    assert "auth-market-token" not in messages
    assert AUTH_USER_ID not in messages
    assert "secret upstream body" not in messages


async def test_public_plugin_list_rejects_unknown_auth_state_as_unavailable(
    client,
    db_session,
    make_plugin,
    monkeypatch,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username="safe-state-fallback",
        email="unknown-state@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-unknown-state",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="unknown-auth-state", name="Unknown State")

    with respx.mock(assert_all_called=True) as router:
        router.post("http://auth-domain:3000/internal/identity/query").mock(
            return_value=Response(
                200,
                json={
                    "users": {
                        AUTH_USER_ID: {
                            "state": "future_state",
                            "username": "must-not-be-public",
                        }
                    },
                    "missing": [],
                },
            )
        )
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(
                200,
                json={
                    "profiles": {
                        AUTH_USER_ID: {
                            "display_name": "Must Not Be Public",
                            "avatar_url": "https://community.example/not-public.webp",
                        }
                    },
                    "missing": [],
                },
            )
        )
        response = await client.get("/api/v1/plugins")

    item = next(
        item for item in response.json()["items"] if item["author_id"] == author.id
    )
    assert item["author_name"] == "safe-state-fallback"
    assert item["author"]["display_name"] is None
    assert item["author"]["avatar_url"] is None
    assert "must-not-be-public" not in response.text
    assert "Must Not Be Public" not in response.text


async def test_projection_timeout_starts_cooldown_after_failure(
    client,
    db_session,
    make_plugin,
    monkeypatch,
    caplog,
) -> None:
    configure_author_sources(monkeypatch)
    author = User(
        username="timeout-fallback",
        email="timeout-cooldown@example.com",
        auth_user_id=AUTH_USER_ID,
        ory_subject="kratos-timeout-cooldown",
        hashed_password="",
        is_active=True,
    )
    db_session.add(author)
    await db_session.commit()
    await db_session.refresh(author)
    await make_plugin(author=author, slug="timeout-cooldown", name="Timeout Cooldown")

    clock = {"now": 10.0}
    monkeypatch.setattr(
        "app.services.personalization_projection_client.monotonic",
        lambda: clock["now"],
    )
    caplog.set_level(logging.CRITICAL)

    with respx.mock(assert_all_called=True) as router:
        def auth_timeout(_request: Request) -> Response:
            clock["now"] = 14.0
            raise httpx.ReadTimeout("auth timed out")

        auth_route = router.post(
            "http://auth-domain:3000/internal/identity/query"
        ).mock(side_effect=auth_timeout)
        router.post("http://community:8000/api/v1/profile-directory/query").mock(
            return_value=Response(
                200,
                json={"profiles": {}, "missing": [AUTH_USER_ID]},
            )
        )
        first = await client.get("/api/v1/plugins")
        clock["now"] = 14.1
        second = await client.get("/api/v1/plugins")

    assert first.status_code == second.status_code == 200
    assert auth_route.call_count == 1
