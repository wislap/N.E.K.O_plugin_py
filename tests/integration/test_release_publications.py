"""Anonymous publication of verified GitHub releases."""

from __future__ import annotations

import pytest
import respx
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import build_zip_with_metadata, create_test_user, login

pytestmark = pytest.mark.asyncio


async def test_verified_release_can_be_published_without_market_authentication(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "release_publication_author",
        "release-publication@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/release-publication/n.e.k.o_plugin_demo",
        slug="demo",
    )
    release_url, expected_sha = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"verified release"),
        tag="v1.2.0",
        owner="release-publication",
        repo="n.e.k.o_plugin_demo",
        asset_name="demo.neko-plugin",
    )

    response = await client.post(
        "/api/v1/release-publications",
        json={"release_url": release_url},
    )

    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["status"] == "published"
    assert payload["version"]["plugin_id"] == plugin.id
    assert payload["version"]["version"] == "1.2.0"
    assert payload["version"]["channel"] == "stable"
    assert payload["version"]["changelog"] is None
    assert payload["version"]["published_by"] is None
    assert payload["version"]["package_sha256"] == expected_sha
    assert payload["version"]["verification_status"] == "passed"


async def test_release_without_standard_evidence_is_not_published(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "unverified_publication_author",
        "unverified-publication@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/unverified-publication/n.e.k.o_plugin_demo",
        slug="demo",
    )
    plugin_id = plugin.id
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"legacy release"),
        tag="v1.2.0",
        owner="unverified-publication",
        repo="n.e.k.o_plugin_demo",
        asset_name="demo.neko-plugin",
        include_evidence=False,
    )

    response = await client.post(
        "/api/v1/release-publications",
        json={"release_url": release_url},
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "release_verification_rejected"
    versions = await client.get(f"/api/v1/plugins/{plugin_id}/versions")
    assert versions.status_code == 200, versions.text
    assert versions.json() == []


async def test_repeated_release_notification_is_idempotent_and_skips_github(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "repeated_publication_author",
        "repeated-publication@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/repeated-publication/n.e.k.o_plugin_demo",
        slug="demo",
    )
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"repeated release"),
        tag="v1.2.0",
        owner="repeated-publication",
        repo="n.e.k.o_plugin_demo",
        asset_name="demo.neko-plugin",
    )

    first = await client.post(
        "/api/v1/release-publications",
        json={"release_url": release_url},
    )
    assert first.status_code == 201, first.text
    respx.calls.reset()

    repeated = await client.post(
        "/api/v1/release-publications",
        json={"release_url": release_url},
    )

    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["status"] == "already_published"
    assert repeated.json()["version"]["id"] == first.json()["version"]["id"]
    assert len(respx.calls) == 0
    versions = await client.get(f"/api/v1/plugins/{plugin.id}/versions")
    assert len(versions.json()) == 1


async def test_yanked_release_cannot_be_published_again(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "yanked_publication_author",
        "yanked-publication@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/yanked-publication/n.e.k.o_plugin_demo",
        slug="demo",
    )
    plugin_id = plugin.id
    author_username = author.username
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"yanked release"),
        tag="v1.2.0",
        owner="yanked-publication",
        repo="n.e.k.o_plugin_demo",
        asset_name="demo.neko-plugin",
    )
    published = await client.post(
        "/api/v1/release-publications",
        json={"release_url": release_url},
    )
    assert published.status_code == 201, published.text
    token = await login(client, author_username)
    yanked = await client.post(
        f"/api/v1/plugins/{plugin_id}/versions/"
        f"{published.json()['version']['id']}/yank",
        headers={"Authorization": f"Bearer {token}"},
        json={"reason": "包文件打包不正确"},
    )
    assert yanked.status_code == 200, yanked.text
    respx.calls.reset()

    repeated = await client.post(
        "/api/v1/release-publications",
        json={"release_url": release_url},
    )

    assert repeated.status_code == 409, repeated.text
    assert repeated.json()["code"] == "version_yanked_cannot_republish"
    assert len(respx.calls) == 0


async def test_unknown_repository_is_rejected_before_github_lookup(
    client: AsyncClient,
):
    release_url = (
        "https://github.com/not-bound/n.e.k.o_plugin_unknown/releases/tag/v1.0.0"
    )
    with respx.mock(assert_all_called=False) as router:
        route = router.get(
            "https://api.github.com/repos/not-bound/"
            "n.e.k.o_plugin_unknown/releases/tags/v1.0.0"
        ).respond(500)

        response = await client.post(
            "/api/v1/release-publications",
            json={"release_url": release_url},
        )

        assert response.status_code == 400, response.text
        assert response.json()["code"] == "release_repo_mismatch"
        assert route.call_count == 0


async def test_publication_request_cannot_choose_release_properties(
    client: AsyncClient,
):
    response = await client.post(
        "/api/v1/release-publications",
        json={
            "release_url": (
                "https://github.com/example/n.e.k.o_plugin_demo/"
                "releases/tag/v1.0.0"
            ),
            "channel": "beta",
        },
    )

    assert response.status_code == 422, response.text


async def test_numeric_release_url_is_rejected_without_github_lookup(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "numeric_publication_author",
        "numeric-publication@example.com",
    )
    await make_plugin(
        author=author,
        repo_url="https://github.com/numeric-publication/n.e.k.o_plugin_demo",
        slug="demo",
    )
    release_url = (
        "https://github.com/numeric-publication/n.e.k.o_plugin_demo/releases/123"
    )
    with respx.mock(assert_all_called=False) as router:
        route = router.get(
            "https://api.github.com/repos/numeric-publication/"
            "n.e.k.o_plugin_demo/releases/123"
        ).respond(500)

        response = await client.post(
            "/api/v1/release-publications",
            json={"release_url": release_url},
        )

        assert response.status_code == 400, response.text
        assert response.json()["code"] == "release_repo_mismatch"
        assert route.call_count == 0


async def test_repository_lookup_preserves_canonical_url_equivalence(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "canonical_publication_author",
        "canonical-publication@example.com",
    )
    await make_plugin(
        author=author,
        repo_url="https://GitHub.com/Canonical-Publication/N.E.K.O_PLUGIN_DEMO.git///",
        slug="demo",
    )
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"canonical release"),
        tag="v1.2.0",
        owner="canonical-publication",
        repo="n.e.k.o_plugin_demo",
        asset_name="demo.neko-plugin",
    )

    response = await client.post(
        "/api/v1/release-publications",
        json={"release_url": release_url},
    )

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "published"
