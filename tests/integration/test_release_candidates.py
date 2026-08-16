from __future__ import annotations

from datetime import datetime

import httpx
import pytest
import respx
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User, Version
from tests.conftest import create_test_user, login

pytestmark = pytest.mark.asyncio


async def test_release_candidates_lists_github_releases_with_package_asset(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
) -> None:
    author = await create_test_user(db_session, "alice", "alice@example.com")
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/alice/n.e.k.o_plugin_demo",
    )
    token = await login(client, "alice")

    with respx.mock(assert_all_called=True) as router:
        router.get(
            "https://api.github.com/repos/alice/n.e.k.o_plugin_demo/releases",
            params={"per_page": "10"},
        ).mock(
            return_value=httpx.Response(
                200,
                json=[
                    {
                        "tag_name": "v0.1.0",
                        "name": "v0.1.0",
                        "html_url": "https://github.com/alice/n.e.k.o_plugin_demo/releases/tag/v0.1.0",
                        "published_at": "2026-05-19T05:12:13Z",
                        "draft": False,
                        "prerelease": False,
                        "assets": [
                            {"name": "demo.market-release-check.txt"},
                            {"name": "demo.neko-plugin"},
                        ],
                    }
                ],
            )
        )

        response = await client.get(
            f"/api/v1/plugins/{plugin.id}/versions/release-candidates",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body == [
        {
            "tag_name": "v0.1.0",
            "name": "v0.1.0",
            "release_url": "https://github.com/alice/n.e.k.o_plugin_demo/releases/tag/v0.1.0",
            "published_at": "2026-05-19T05:12:13Z",
            "draft": False,
            "prerelease": False,
            "asset_names": ["demo.market-release-check.txt", "demo.neko-plugin"],
            "has_package_asset": True,
            "publication_state": "available",
            "existing_version_id": None,
            "yanked_reason": None,
        }
    ]


async def test_release_candidates_expose_available_published_and_yanked_states(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
) -> None:
    author = await create_test_user(
        db_session,
        "candidate_author",
        "candidate-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/candidate-author/candidate-plugin",
    )
    token = await login(client, author.username)
    headers = {"Authorization": f"Bearer {token}"}

    published_v1 = Version(
        plugin_id=plugin.id,
        version="0.1.0",
        channel="stable",
        is_latest=False,
        yanked_at=datetime(2026, 8, 10, 8, 30),
        yanked_reason="broken package",
        yanked_by=author.id,
        published_by=author.id,
        release_url=(
            "https://github.com/candidate-author/candidate-plugin/"
            "releases/tag/v0.1.0"
        ),
        release_tag="0.1.0",
        package_url="https://example.com/v0.1.0.neko-plugin",
        package_sha256="1" * 64,
        verification_status="unverified",
    )
    published_v2 = Version(
        plugin_id=plugin.id,
        version="0.2.0",
        channel="stable",
        is_latest=True,
        published_by=author.id,
        release_url=(
            "https://github.com/candidate-author/candidate-plugin/"
            "releases/tag/v0.2.0"
        ),
        release_tag="0.2.0",
        package_url="https://example.com/v0.2.0.neko-plugin",
        package_sha256="2" * 64,
        verification_status="unverified",
    )
    db_session.add_all([published_v1, published_v2])
    await db_session.commit()
    await db_session.refresh(published_v1)
    await db_session.refresh(published_v2)
    published_v1_id = published_v1.id
    published_v2_id = published_v2.id

    def release(tag: str) -> dict:
        return {
            "tag_name": tag,
            "name": tag,
            "html_url": (
                "https://github.com/candidate-author/candidate-plugin/"
                f"releases/tag/{tag}"
            ),
            "published_at": "2026-08-10T08:00:00Z",
            "draft": False,
            "prerelease": False,
            "assets": [{"name": "candidate-plugin.neko-plugin"}],
        }

    with respx.mock(assert_all_called=True) as router:
        router.get(
            "https://api.github.com/repos/candidate-author/candidate-plugin/releases",
            params={"per_page": "10"},
        ).mock(
            return_value=httpx.Response(
                200,
                json=[release("v0.3.0"), release("v0.2.0"), release("v0.1.0")],
            )
        )
        response = await client.get(
            f"/api/v1/plugins/{plugin.id}/versions/release-candidates",
            headers=headers,
        )

    assert response.status_code == 200, response.text
    states = {
        item["tag_name"]: (
            item["publication_state"],
            item["existing_version_id"],
            item["yanked_reason"],
        )
        for item in response.json()
    }
    assert states == {
        "v0.3.0": ("available", None, None),
        "v0.2.0": ("published", published_v2_id, None),
        "v0.1.0": ("yanked", published_v1_id, "broken package"),
    }


async def test_release_candidates_maps_github_timeout_to_controlled_502(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
) -> None:
    author = await create_test_user(
        db_session,
        "candidate_timeout_author",
        "candidate-timeout@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url=(
            "https://github.com/candidate-timeout-author/candidate-timeout-plugin"
        ),
    )
    token = await login(client, author.username)

    with respx.mock(assert_all_called=False) as router:
        router.get(
            "https://api.github.com/repos/candidate-timeout-author/"
            "candidate-timeout-plugin/releases",
            params={"per_page": "10"},
        ).mock(side_effect=httpx.ConnectTimeout("GitHub connect timed out"))
        response = await client.get(
            f"/api/v1/plugins/{plugin.id}/versions/release-candidates",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 502
    assert response.json()["code"] == "release_publish_failed"


async def test_release_candidates_maps_invalid_json_to_controlled_502(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
) -> None:
    author = await create_test_user(
        db_session,
        "candidate_invalid_json_author",
        "candidate-invalid-json@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url=(
            "https://github.com/candidate-invalid-json-author/"
            "candidate-invalid-json-plugin"
        ),
    )
    token = await login(client, author.username)

    with respx.mock(assert_all_called=True) as router:
        github_route = router.get(
            "https://api.github.com/repos/candidate-invalid-json-author/"
            "candidate-invalid-json-plugin/releases",
            params={"per_page": "10"},
        ).mock(
            return_value=httpx.Response(
                200,
                text="<html>upstream error</html>",
                headers={"Content-Type": "text/html"},
            )
        )
        response = await client.get(
            f"/api/v1/plugins/{plugin.id}/versions/release-candidates",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert github_route.call_count == 2
    assert response.status_code == 502
    assert response.json()["code"] == "release_publish_failed"


async def test_release_candidates_maps_invalid_json_shape_to_controlled_502(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
) -> None:
    author = await create_test_user(
        db_session,
        "candidate_invalid_shape_author",
        "candidate-invalid-shape@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url=(
            "https://github.com/candidate-invalid-shape-author/"
            "candidate-invalid-shape-plugin"
        ),
    )
    token = await login(client, author.username)

    with respx.mock(assert_all_called=True) as router:
        github_route = router.get(
            "https://api.github.com/repos/candidate-invalid-shape-author/"
            "candidate-invalid-shape-plugin/releases",
            params={"per_page": "10"},
        ).mock(return_value=httpx.Response(200, json=[None]))
        response = await client.get(
            f"/api/v1/plugins/{plugin.id}/versions/release-candidates",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert github_route.call_count == 2
    assert response.status_code == 502
    assert response.json()["code"] == "release_publish_failed"


async def test_release_candidates_do_not_hold_database_transaction_during_github_read(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
) -> None:
    author = await create_test_user(
        db_session,
        "candidate_transaction_author",
        "candidate-transaction@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url=(
            "https://github.com/candidate-transaction-author/"
            "candidate-transaction-plugin"
        ),
    )
    token = await login(client, author.username)

    def github_response(_request: httpx.Request) -> httpx.Response:
        assert db_session.in_transaction() is False
        return httpx.Response(200, json=[])

    with respx.mock(assert_all_called=True) as router:
        router.get(
            "https://api.github.com/repos/candidate-transaction-author/"
            "candidate-transaction-plugin/releases",
            params={"per_page": "10"},
        ).mock(side_effect=github_response)
        response = await client.get(
            f"/api/v1/plugins/{plugin.id}/versions/release-candidates",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 200, response.text
    assert response.json() == []


async def test_release_candidates_reject_a_flushed_caller_write(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
) -> None:
    author = await create_test_user(
        db_session,
        "candidate_flushed_author",
        "candidate-flushed-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url=(
            "https://github.com/candidate-flushed-author/"
            "candidate-flushed-plugin"
        ),
    )
    plugin_id = plugin.id
    token = await login(client, author.username)
    original_email = author.email
    author_id = author.id
    author.email = "must-not-be-committed@example.com"
    await db_session.flush()

    with respx.mock(assert_all_called=False) as router:
        github_route = router.get(
            "https://api.github.com/repos/candidate-flushed-author/"
            "candidate-flushed-plugin/releases",
            params={"per_page": "10"},
        ).mock(return_value=httpx.Response(200, json=[]))
        with pytest.raises(RuntimeError, match="pending database writes"):
            await client.get(
                f"/api/v1/plugins/{plugin_id}/versions/release-candidates",
                headers={"Authorization": f"Bearer {token}"},
            )

    assert github_route.call_count == 0
    await db_session.rollback()
    assert await db_session.scalar(
        select(User.email).where(User.id == author_id)
    ) == original_email
