from __future__ import annotations

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utc_now
from app.models.plugin import Plugin, PluginStatus
from tests.conftest import create_test_user


pytestmark = pytest.mark.asyncio


async def create_plugin(
    db: AsyncSession,
    *,
    author_id: int,
    slug: str,
    status: PluginStatus = PluginStatus.APPROVED,
    downloads: int = 0,
    likes: int = 0,
) -> Plugin:
    plugin = Plugin(
        name=slug.replace("_", " ").title(),
        slug=slug,
        author_id=author_id,
        author_name="public-author",
        status=status,
        download_count=downloads,
        likes=likes,
        tags=[],
    )
    db.add(plugin)
    await db.commit()
    await db.refresh(plugin)
    return plugin


async def test_anonymous_reader_gets_only_the_public_author_projection(
    client: AsyncClient,
    db_session: AsyncSession,
):
    author = await create_test_user(
        db_session,
        "public_author",
        "private-author@example.com",
    )
    author.display_name = "Public Author"
    author.avatar_url = "https://cdn.example.com/public-author.png"
    author.bio = "Builds useful N.E.K.O plugins."
    author.website = "https://author.example.com"
    author.created_at = None  # Legacy rows may not have a join timestamp.
    await create_plugin(
        db_session,
        author_id=author.id,
        slug="public_plugin_one",
        downloads=12,
        likes=3,
    )
    await create_plugin(
        db_session,
        author_id=author.id,
        slug="public_plugin_two",
        downloads=8,
        likes=2,
    )

    response = await client.get(f"/api/v1/authors/{author.id}")

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {
        "id",
        "username",
        "display_name",
        "avatar_url",
        "bio",
        "website",
        "stats",
    }
    assert payload["id"] == author.id
    assert payload["username"] == "public_author"
    assert payload["display_name"] == "Public Author"
    assert payload["avatar_url"] == "https://cdn.example.com/public-author.png"
    assert payload["bio"] == "Builds useful N.E.K.O plugins."
    assert payload["website"] == "https://author.example.com"
    assert payload["stats"] == {
        "published_plugins": 2,
        "total_downloads": 20,
        "total_likes": 5,
    }
    assert "email" not in payload
    assert "auth_user_id" not in payload
    assert "ory_subject" not in payload
    assert "is_active" not in payload


async def test_public_author_plugins_are_paginated_and_approved_only(
    client: AsyncClient,
    db_session: AsyncSession,
):
    author = await create_test_user(
        db_session,
        "listed_author",
        "listed-author@example.com",
    )
    await create_plugin(
        db_session,
        author_id=author.id,
        slug="listed_plugin_one",
        downloads=4,
    )
    await create_plugin(
        db_session,
        author_id=author.id,
        slug="listed_plugin_two",
        downloads=5,
    )
    await create_plugin(
        db_session,
        author_id=author.id,
        slug="disabled_plugin",
        status=PluginStatus.DISABLED,
        downloads=999,
    )

    response = await client.get(
        f"/api/v1/authors/{author.id}/plugins?page=1&page_size=1"
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    assert payload["page"] == 1
    assert payload["page_size"] == 1
    assert payload["total_pages"] == 2
    assert payload["has_next"] is True
    assert len(payload["items"]) == 1
    assert payload["items"][0]["slug"] in {
        "listed_plugin_one",
        "listed_plugin_two",
    }
    assert all(item["status"] == "approved" for item in payload["items"])


async def test_non_public_accounts_do_not_create_a_public_user_directory(
    client: AsyncClient,
    db_session: AsyncSession,
):
    inactive = await create_test_user(
        db_session,
        "inactive_author",
        "inactive-author@example.com",
    )
    inactive.is_active = False
    await create_plugin(
        db_session,
        author_id=inactive.id,
        slug="inactive_author_plugin",
    )

    deleted = await create_test_user(
        db_session,
        "deleted_author",
        "deleted-author@example.com",
    )
    deleted.deleted_at = utc_now()
    await create_plugin(
        db_session,
        author_id=deleted.id,
        slug="deleted_author_plugin",
    )

    disabled_only = await create_test_user(
        db_session,
        "disabled_only_author",
        "disabled-only-author@example.com",
    )
    await create_plugin(
        db_session,
        author_id=disabled_only.id,
        slug="disabled_only_plugin",
        status=PluginStatus.DISABLED,
    )

    no_plugins = await create_test_user(
        db_session,
        "no_plugins_author",
        "no-plugins-author@example.com",
    )

    for author in (inactive, deleted, disabled_only, no_plugins):
        profile = await client.get(f"/api/v1/authors/{author.id}")
        plugins = await client.get(f"/api/v1/authors/{author.id}/plugins")
        assert profile.status_code == 404
        assert plugins.status_code == 404


async def test_private_user_endpoint_still_requires_authentication(
    client: AsyncClient,
    db_session: AsyncSession,
):
    author = await create_test_user(
        db_session,
        "private_endpoint_author",
        "private-endpoint-author@example.com",
    )

    response = await client.get(f"/api/v1/users/{author.id}")

    assert response.status_code == 401
