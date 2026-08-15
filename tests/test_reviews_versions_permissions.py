import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PluginLike
from tests.conftest import create_test_user
from tests.review_test_helpers import record_deterministic_review_evidence


pytestmark = pytest.mark.asyncio


async def login(client: AsyncClient, username: str, password: str = "Str0ngPass!42") -> str:
    return f"test-ory-token:{username}"


async def create_plugin(
    client: AsyncClient,
    db_session: AsyncSession,
    owner_token: str,
    admin_token: str,
    slug: str = "owned-plugin",
) -> dict:
    repo_slug = slug.replace("-", "_")
    draft_response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={
            "repo_url": f"https://github.com/neko/n.e.k.o_plugin_{repo_slug}",
            "plugin_name": "Owned Plugin",
            "plugin_slug": repo_slug,
            "description": "Plugin for permission tests",
            "short_description": "Permission tests",
        },
    )
    assert draft_response.status_code == 201
    draft = draft_response.json()

    submit_response = await client.post(
        f"/api/v1/review/submissions/{draft['id']}/submit",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert submit_response.status_code == 200
    await record_deterministic_review_evidence(
        db_session,
        draft["current_snapshot_id"],
    )

    start_response = await client.post(
        f"/api/v1/admin/review/submissions/{draft['id']}/start",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert start_response.status_code == 200
    case_id = start_response.json()["current_review_case_id"]

    approve_response = await client.post(
        f"/api/v1/admin/review/cases/{case_id}/approve",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"summary": "发布后允许评论", "force": True},
    )
    assert approve_response.status_code == 200
    plugin_id = approve_response.json()["plugin_id"]
    assert plugin_id is not None

    plugin_response = await client.get(f"/api/v1/plugins/{plugin_id}")
    assert plugin_response.status_code == 200
    return plugin_response.json()


async def test_legacy_review_mutations_require_login_and_are_retired(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "owner", "review-owner@example.com")
    await create_test_user(db_session, "reviewer", "reviewer@example.com")
    await create_test_user(db_session, "admin", "review-admin@example.com", is_admin=True)

    owner_token = await login(client, "owner")
    reviewer_token = await login(client, "reviewer")
    admin_token = await login(client, "admin")
    plugin = await create_plugin(client, db_session, owner_token, admin_token, "review-target")

    anonymous_create = await client.post(
        f"/api/v1/plugins/{plugin['id']}/reviews",
        json={"title": "Nice"},
    )
    assert anonymous_create.status_code in {401, 403}

    retired_create = await client.post(
        f"/api/v1/plugins/{plugin['id']}/reviews",
        headers={"Authorization": f"Bearer {reviewer_token}"},
        json={"title": "Nice", "content": "Works well"},
    )
    assert retired_create.status_code == 410

    retired_update = await client.put(
        "/api/v1/reviews/123456",
        headers={"Authorization": f"Bearer {reviewer_token}"},
        json={"title": "Changed"},
    )
    assert retired_update.status_code == 410

    retired_delete = await client.delete(
        "/api/v1/reviews/123456",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert retired_delete.status_code == 410


async def test_plugin_like_toggle_updates_user_state_and_count(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "like_owner", "like-owner@example.com")
    await create_test_user(db_session, "liker", "liker@example.com")
    await create_test_user(db_session, "like_admin", "like-admin@example.com", is_admin=True)

    owner_token = await login(client, "like_owner")
    liker_token = await login(client, "liker")
    admin_token = await login(client, "like_admin")
    plugin = await create_plugin(client, db_session, owner_token, admin_token, "like-target")

    anonymous_like = await client.put(f"/api/v1/plugins/{plugin['id']}/like?liked=true")
    assert anonymous_like.status_code in {401, 403}

    like_response = await client.put(
        f"/api/v1/plugins/{plugin['id']}/like?liked=true",
        headers={"Authorization": f"Bearer {liker_token}"},
    )
    assert like_response.status_code == 200
    assert like_response.json()["liked"] is True
    assert like_response.json()["likes"] == 1

    plugin_response = await client.get(
        f"/api/v1/plugins/{plugin['id']}",
        headers={"Authorization": f"Bearer {liker_token}"},
    )
    assert plugin_response.status_code == 200
    assert plugin_response.json()["likes"] == 1
    assert plugin_response.json()["liked_by_current_user"] is True

    duplicate_like = await client.put(
        f"/api/v1/plugins/{plugin['id']}/like?liked=true",
        headers={"Authorization": f"Bearer {liker_token}"},
    )
    assert duplicate_like.status_code == 200
    assert duplicate_like.json()["likes"] == 1

    unlike_response = await client.put(
        f"/api/v1/plugins/{plugin['id']}/like?liked=false",
        headers={"Authorization": f"Bearer {liker_token}"},
    )
    assert unlike_response.status_code == 200
    assert unlike_response.json()["liked"] is False
    assert unlike_response.json()["likes"] == 0

    assert await db_session.scalar(
        select(PluginLike.id).where(PluginLike.plugin_id == plugin["id"])
    ) is None


async def test_unverified_email_blocks_user_write_actions(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "verified_owner", "verified-owner@example.com")
    await create_test_user(
        db_session,
        "unverified_member",
        "unverified-member@example.com",
        email_verified=False,
    )
    await create_test_user(db_session, "verified_admin", "verified-admin@example.com", is_admin=True)

    owner_token = await login(client, "verified_owner")
    unverified_token = await login(client, "unverified_member")
    admin_token = await login(client, "verified_admin")
    plugin = await create_plugin(client, db_session, owner_token, admin_token, "unverified-write-target")

    draft_response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={"Authorization": f"Bearer {unverified_token}"},
        json={
            "repo_url": "https://github.com/neko/n.e.k.o_plugin_unverified",
            "plugin_name": "Unverified Plugin",
            "plugin_slug": "unverified-plugin",
        },
    )
    assert draft_response.status_code == 403
    assert draft_response.json()["detail"] == "请先验证邮箱"

    like_response = await client.put(
        f"/api/v1/plugins/{plugin['id']}/like?liked=true",
        headers={"Authorization": f"Bearer {unverified_token}"},
    )
    assert like_response.status_code == 403
    assert like_response.json()["detail"] == "请先验证邮箱"

    review_response = await client.post(
        f"/api/v1/plugins/{plugin['id']}/reviews",
        headers={"Authorization": f"Bearer {unverified_token}"},
        json={"title": "Blocked"},
    )
    assert review_response.status_code == 403
    assert review_response.json()["detail"] == "请先验证邮箱"


async def test_versions_require_plugin_owner_or_admin(
    client: AsyncClient,
    db_session: AsyncSession,
):
    """旧的 POST/DELETE /versions 路由已删除（market-version-management spec），
    新的覆盖矩阵在 tests/integration/test_publish_from_release.py 与
    tests/integration/test_yank.py 中。本占位用例确认这两条旧路由已 404。"""
    await create_test_user(db_session, "owner", "version-owner@example.com")
    await create_test_user(db_session, "admin", "version-admin@example.com", is_admin=True)

    owner_token = await login(client, "owner")
    admin_token = await login(client, "admin")
    plugin = await create_plugin(client, db_session, owner_token, admin_token, "version-target")

    legacy_create = await client.post(
        f"/api/v1/plugins/{plugin['id']}/versions",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"version": "1.1.0", "download_url": "https://example.com/plugin.zip"},
    )
    assert legacy_create.status_code in {404, 405}

    legacy_delete = await client.delete(
        f"/api/v1/plugins/{plugin['id']}/versions/1",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert legacy_delete.status_code in {404, 405}
