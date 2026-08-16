"""publish-from-release 错误码与成功路径覆盖矩阵（spec R3 / R9）。"""

from __future__ import annotations

import asyncio
import hashlib

import httpx
import pytest
import respx
from httpx import AsyncClient
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors.version_errors import VersionDomainError
from app.models import Plugin, PluginStatus, User, Version
from app.services.release_fetcher import ResolvedRelease
from app.services.version_service import VersionService
from tests.conftest import (
    build_zip_with_metadata,
    create_test_user,
    login,
)

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("workflow_event", ["push", "workflow_dispatch"])
async def test_publish_from_release_success(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
    workflow_event: str,
):
    """作者发版成功 → 201 + GitHub digest 与 Action evidence 字段。"""
    author = await create_test_user(db_session, "alice", "alice@example.com")
    plugin = await make_plugin(
        author=author, repo_url="https://github.com/alice/myplugin"
    )
    token = await login(client, "alice")

    asset_bytes = build_zip_with_metadata(b"x" * 32, payload_hash="a" * 64)
    release_url, expected_sha = mock_github_release(
        asset_bytes=asset_bytes,
        tag="v1.0.0",
        owner="alice",
        repo="myplugin",
        workflow_event=workflow_event,
    )

    resp = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": release_url, "channel": "stable", "changelog": "hi"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["version"] == "1.0.0"
    assert body["channel"] == "stable"
    assert body["is_latest"] is True
    assert body["yanked_at"] is None
    assert body["package_sha256"] == expected_sha
    assert body["package_url"].endswith("myplugin.neko-plugin")
    assert body["payload_hash"] == "a" * 64
    assert body["release_tag"] == "1.0.0"  # 后端去前导 v
    assert body["verification_status"] == "passed"


async def test_publish_reads_evidence_through_release_asset_api(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    """标准 evidence 不依赖 github.com 的 browser download 路径。"""
    author = await create_test_user(
        db_session,
        "asset_api_author",
        "asset-api-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/asset-api-author/asset-api-plugin",
        slug="asset-api-plugin",
    )
    token = await login(client, author.username)
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"asset-api"),
        tag="v1.0.0",
        owner="asset-api-author",
        repo="asset-api-plugin",
    )

    response = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": release_url},
    )

    assert response.status_code == 201, response.text
    assert response.json()["verification_status"] == "passed"


async def test_publish_does_not_hold_database_transaction_during_github_read(
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "transaction_author",
        "transaction-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/transaction-author/transaction-plugin",
        slug="transaction-plugin",
    )

    class ObservingFetcher:
        async def fetch_and_resolve(self, **_kwargs) -> ResolvedRelease:
            assert db_session.in_transaction() is False
            return ResolvedRelease(
                package_url=(
                    "https://github.com/transaction-author/transaction-plugin/"
                    "releases/download/v1.0.0/transaction-plugin.neko-plugin"
                ),
                package_sha256="1" * 64,
                payload_hash=None,
                release_tag="1.0.0",
                release_url_canonical=(
                    "https://github.com/transaction-author/transaction-plugin/"
                    "releases/tag/v1.0.0"
                ),
                source_commit="2" * 40,
                asset_filename="transaction-plugin.neko-plugin",
                asset_bytes_size=1,
                verification_status="unverified",
                verification_summary="legacy release",
            )

    version = await VersionService.publish_from_release(
        db_session,
        plugin=plugin,
        actor=author,
        release_url=(
            "https://github.com/transaction-author/transaction-plugin/"
            "releases/tag/v1.0.0"
        ),
        fetcher=ObservingFetcher(),
    )

    assert version.version == "1.0.0"


async def test_publish_rejects_a_previously_flushed_caller_write(
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "flushed_write_author",
        "flushed-write-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/flushed-write/transaction-plugin",
        slug="flushed-write-plugin",
    )
    original_email = author.email
    author_id = author.id
    plugin_id = plugin.id
    author.email = "must-not-be-committed@example.com"
    await db_session.flush()

    class ObservingFetcher:
        async def fetch_and_resolve(self, **_kwargs) -> ResolvedRelease:
            assert db_session.in_transaction() is False
            return ResolvedRelease(
                package_url=(
                    "https://github.com/flushed-write/transaction-plugin/"
                    "releases/download/v1.0.0/transaction-plugin.neko-plugin"
                ),
                package_sha256="5" * 64,
                payload_hash=None,
                release_tag="1.0.0",
                release_url_canonical=(
                    "https://github.com/flushed-write/transaction-plugin/"
                    "releases/tag/v1.0.0"
                ),
                source_commit="6" * 40,
                asset_filename="transaction-plugin.neko-plugin",
                asset_bytes_size=1,
                verification_status="unverified",
                verification_summary="legacy release",
            )

    with pytest.raises(RuntimeError, match="pending database writes"):
        await VersionService.publish_from_release(
            db_session,
            plugin=plugin,
            actor=author,
            release_url=(
                "https://github.com/flushed-write/transaction-plugin/"
                "releases/tag/v1.0.0"
            ),
            fetcher=ObservingFetcher(),
        )

    await db_session.rollback()
    assert await db_session.scalar(
        select(Plugin.author_id).where(Plugin.id == plugin_id)
    ) == author_id
    assert await db_session.scalar(
        select(User.email).where(User.id == author_id)
    ) == original_email


async def test_publish_rejects_a_raw_sql_caller_write(
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "raw_sql_write_author",
        "raw-sql-write-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/raw-sql-write/transaction-plugin",
        slug="raw-sql-write-plugin",
    )
    author_id = author.id
    original_email = author.email
    await db_session.execute(
        text("UPDATE users SET email = :email WHERE id = :user_id"),
        {"email": "must-not-be-committed@example.com", "user_id": author_id},
    )

    class UnexpectedFetcher:
        async def fetch_and_resolve(self, **_kwargs) -> ResolvedRelease:
            raise AssertionError("GitHub must not be called after caller DML")

    with pytest.raises(RuntimeError, match="pending database writes"):
        await VersionService.publish_from_release(
            db_session,
            plugin=plugin,
            actor=author,
            release_url=(
                "https://github.com/raw-sql-write/transaction-plugin/"
                "releases/tag/v1.0.0"
            ),
            fetcher=UnexpectedFetcher(),
        )

    await db_session.rollback()
    assert await db_session.scalar(
        select(User.email).where(User.id == author_id)
    ) == original_email


async def test_manual_publish_revalidates_approved_status_after_github_read(
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "status_change_author",
        "status-change-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/status-change/transaction-plugin",
        slug="status-change-plugin",
    )
    plugin_id = plugin.id

    class StatusChangingFetcher:
        async def fetch_and_resolve(self, **_kwargs) -> ResolvedRelease:
            await db_session.execute(
                update(Plugin)
                .where(Plugin.id == plugin_id)
                .values(status=PluginStatus.DISABLED)
            )
            await db_session.commit()
            return ResolvedRelease(
                package_url=(
                    "https://github.com/status-change/transaction-plugin/"
                    "releases/download/v1.0.0/transaction-plugin.neko-plugin"
                ),
                package_sha256="7" * 64,
                payload_hash=None,
                release_tag="1.0.0",
                release_url_canonical=(
                    "https://github.com/status-change/transaction-plugin/"
                    "releases/tag/v1.0.0"
                ),
                source_commit="8" * 40,
                asset_filename="transaction-plugin.neko-plugin",
                asset_bytes_size=1,
                verification_status="unverified",
                verification_summary="legacy release",
            )

    with pytest.raises(VersionDomainError) as caught:
        await VersionService.publish_from_release(
            db_session,
            plugin=plugin,
            actor=author,
            release_url=(
                "https://github.com/status-change/transaction-plugin/"
                "releases/tag/v1.0.0"
            ),
            fetcher=StatusChangingFetcher(),
        )

    assert caught.value.code == "release_repo_mismatch"
    assert await db_session.scalar(
        select(Version.id).where(Version.plugin_id == plugin_id)
    ) is None


async def test_publish_survives_postgresql_idle_transaction_timeout(
    db_session: AsyncSession,
    make_plugin,
):
    if db_session.bind is None or db_session.bind.dialect.name != "postgresql":
        pytest.skip("requires PostgreSQL")

    author = await create_test_user(
        db_session,
        "postgres_timeout_author",
        "postgres-timeout-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/postgres-timeout/transaction-plugin",
        slug="postgres-transaction-plugin",
    )
    await db_session.execute(
        text("SET idle_in_transaction_session_timeout = '250ms'")
    )
    await db_session.commit()

    class SlowFetcher:
        async def fetch_and_resolve(self, **_kwargs) -> ResolvedRelease:
            assert db_session.in_transaction() is False
            await asyncio.sleep(0.4)
            return ResolvedRelease(
                package_url=(
                    "https://github.com/postgres-timeout/transaction-plugin/"
                    "releases/download/v1.0.0/transaction-plugin.neko-plugin"
                ),
                package_sha256="3" * 64,
                payload_hash=None,
                release_tag="1.0.0",
                release_url_canonical=(
                    "https://github.com/postgres-timeout/transaction-plugin/"
                    "releases/tag/v1.0.0"
                ),
                source_commit="4" * 40,
                asset_filename="transaction-plugin.neko-plugin",
                asset_bytes_size=1,
                verification_status="unverified",
                verification_summary="legacy release",
            )

    version = await VersionService.publish_from_release(
        db_session,
        plugin=plugin,
        actor=author,
        release_url=(
            "https://github.com/postgres-timeout/transaction-plugin/"
            "releases/tag/v1.0.0"
        ),
        fetcher=SlowFetcher(),
    )

    assert version.version == "1.0.0"
    assert await db_session.scalar(text("SELECT 1")) == 1


async def test_publish_from_legacy_release_without_action_evidence_is_unverified(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    author = await create_test_user(db_session, "legacy", "legacy@example.com")
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/legacy/legacyplugin",
    )
    token = await login(client, author.username)
    release_url, expected_sha = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"legacy payload"),
        tag="v1.0.0",
        owner="legacy",
        repo="legacyplugin",
        include_evidence=False,
    )

    response = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": release_url, "channel": "stable"},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["package_sha256"] == expected_sha
    assert body["verification_status"] == "unverified"
    assert body["payload_hash"] is None
    assert "未提供标准 GitHub Actions 发布证据" in body["verification_summary"]

    plugin_response = await client.get(f"/api/v1/plugins/{plugin.id}")
    assert plugin_response.status_code == 200
    latest = plugin_response.json()["latest_version"]
    assert latest["verification_status"] == "unverified"
    assert "未提供标准 GitHub Actions 发布证据" in latest["verification_summary"]


async def test_publish_accepts_canonical_case_and_dot_git_repo_variants(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    author = await create_test_user(db_session, "canonical", "canonical@example.com")
    plugin = await make_plugin(
        author=author,
        repo_url="HTTPS://GITHUB.COM/Canonical/MyPlugin.GIT/",
        slug="myplugin",
    )
    token = await login(client, author.username)
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"canonical release"),
        tag="v1.0.0",
        owner="canonical",
        repo="myplugin",
        include_evidence=False,
    )

    response = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": release_url, "channel": "stable"},
    )

    assert response.status_code == 201, response.text
    assert response.json()["version"] == "1.0.0"


async def test_publish_does_not_fallback_when_present_action_evidence_is_invalid(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    author = await create_test_user(db_session, "invalid", "invalid@example.com")
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/invalid/invalidplugin",
    )
    token = await login(client, author.username)
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"invalid evidence"),
        tag="v1.0.0",
        owner="invalid",
        repo="invalidplugin",
        evidence_package_sha256="0" * 64,
    )

    response = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": release_url, "channel": "stable"},
    )

    assert response.status_code == 502
    assert response.json()["code"] == "release_publish_failed"


async def test_publish_rejects_release_assets_replaced_after_the_successful_run(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "replaced_assets",
        "replaced-assets@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/replaced-assets/replaced_assets",
    )
    token = await login(client, author.username)
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"replacement package"),
        tag="v1.0.0",
        owner="replaced-assets",
        repo="replaced_assets",
        action_artifact_package_sha256="1" * 64,
    )

    response = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": release_url, "channel": "stable"},
    )

    assert response.status_code == 502
    assert response.json()["code"] == "release_publish_failed"
    assert "Actions artifact" in response.json()["detail"]


async def test_publish_rejects_an_incomplete_action_artifact_listing(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "artifact_pagination",
        "artifact-pagination@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/artifact-pagination/artifact_pagination",
    )
    token = await login(client, author.username)
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"pagination package"),
        tag="v1.0.0",
        owner="artifact-pagination",
        repo="artifact_pagination",
        action_artifact_total_count=101,
    )

    response = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": release_url, "channel": "stable"},
    )

    assert response.status_code == 502
    assert response.json()["code"] == "release_publish_failed"
    assert "artifact 元数据" in response.json()["detail"]


@pytest.mark.parametrize("workflow_event", ["push", "workflow_dispatch"])
async def test_publish_from_release_rejects_branch_workflow_run(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
    workflow_event: str,
):
    author = await create_test_user(db_session, "alice", "alice@example.com")
    plugin = await make_plugin(
        author=author, repo_url="https://github.com/alice/myplugin"
    )
    token = await login(client, "alice")
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"x" * 32),
        tag="v1.0.0",
        owner="alice",
        repo="myplugin",
        workflow_event=workflow_event,
        workflow_head_branch="main",
        evidence_ref_type="branch",
        evidence_ref_name="main",
    )

    response = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": release_url, "channel": "stable"},
    )

    assert response.status_code == 502
    assert response.json()["code"] == "release_publish_failed"


async def test_publish_from_release_forbidden_for_non_author(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    """非作者非 admin → 403 forbidden。"""
    author = await create_test_user(db_session, "alice", "alice@example.com")
    await create_test_user(db_session, "bob", "bob@example.com")
    plugin = await make_plugin(author=author)
    bob_token = await login(client, "bob")

    asset_bytes = build_zip_with_metadata(b"x")
    release_url, _ = mock_github_release(
        asset_bytes=asset_bytes, tag="v1.0.0", owner="alice", repo="myplugin"
    )

    resp = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {bob_token}"},
        json={"release_url": release_url},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == "forbidden"


async def test_publish_from_release_repo_mismatch(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    """release owner/repo 与 plugin.repo_url 不一致 → 400 release_repo_mismatch。"""
    author = await create_test_user(db_session, "alice", "alice@example.com")
    plugin = await make_plugin(author=author, repo_url="https://github.com/alice/myplugin")
    token = await login(client, "alice")

    asset_bytes = build_zip_with_metadata(b"x")
    release_url, _ = mock_github_release(
        asset_bytes=asset_bytes, tag="v1.0.0", owner="other", repo="otherrepo"
    )

    resp = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": release_url},
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == "release_repo_mismatch"


async def test_publish_from_release_invalid_channel(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    """非法 channel → 400 invalid_channel（请求被 Pydantic Literal 校验或 service）。"""
    author = await create_test_user(db_session, "alice", "alice@example.com")
    plugin = await make_plugin(author=author)
    token = await login(client, "alice")

    resp = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": "https://github.com/alice/myplugin/releases/tag/v1.0.0", "channel": "nightly"},
    )
    # Pydantic Literal["stable","beta"] 会先抛 422；如果未来放宽 schema
    # 走 service 校验则 400 invalid_channel。两者都接受。
    assert resp.status_code in (400, 422)
    if resp.status_code == 400:
        assert resp.json()["code"] == "invalid_channel"


async def test_publish_from_release_asset_not_found(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    """release 中无 .neko-plugin / .neko-bundle → 400 release_asset_not_found。"""
    author = await create_test_user(db_session, "alice", "alice@example.com")
    plugin = await make_plugin(author=author, repo_url="https://github.com/alice/myplugin")
    token = await login(client, "alice")

    with respx.mock(assert_all_called=False) as router:
        router.get(
            "https://api.github.com/repos/alice/myplugin/releases/tags/v1.0.0"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "tag_name": "v1.0.0",
                    "html_url": "https://github.com/alice/myplugin/releases/tag/v1.0.0",
                    "target_commitish": "0" * 40,
                    "assets": [
                        {
                            "name": "source.tar.gz",
                            "browser_download_url": "https://example.com/source.tar.gz",
                            "size": 100,
                        }
                    ],
                },
            )
        )

        resp = await client.post(
            f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "release_url": "https://github.com/alice/myplugin/releases/tag/v1.0.0",
            },
        )
    assert resp.status_code == 400, resp.text
    assert resp.json()["code"] == "release_asset_not_found"


async def test_publish_from_release_maps_invalid_asset_shape_to_controlled_502(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "invalid_asset_shape_author",
        "invalid-asset-shape@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/invalid-shape/release-plugin",
    )
    token = await login(client, author.username)

    with respx.mock(assert_all_called=True) as router:
        github_route = router.get(
            "https://api.github.com/repos/invalid-shape/release-plugin/"
            "releases/tags/v1.0.0"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "tag_name": "v1.0.0",
                    "html_url": (
                        "https://github.com/invalid-shape/release-plugin/"
                        "releases/tag/v1.0.0"
                    ),
                    "assets": ["not-an-asset-object"],
                },
            )
        )
        response = await client.post(
            f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "release_url": (
                    "https://github.com/invalid-shape/release-plugin/"
                    "releases/tag/v1.0.0"
                )
            },
        )

    assert github_route.call_count == 2
    assert response.status_code == 502
    assert response.json()["code"] == "release_publish_failed"


async def test_publish_from_release_version_already_exists(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    """同 (plugin, version) 二次发版 → 409 version_already_exists。"""
    author = await create_test_user(db_session, "alice", "alice@example.com")
    plugin = await make_plugin(author=author, repo_url="https://github.com/alice/myplugin")
    token = await login(client, "alice")

    asset_bytes = build_zip_with_metadata(b"x")
    release_url, _ = mock_github_release(
        asset_bytes=asset_bytes, tag="v1.0.0", owner="alice", repo="myplugin"
    )

    first = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": release_url},
    )
    assert first.status_code == 201, first.text

    # 重发同 release_url —— 同 release_url 被同 mock 二次注册才能 fire；
    # 这里直接复用，respx mock 仍然有效（同一 fixture context 内）。
    second = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": release_url},
    )
    assert second.status_code == 409
    assert second.json()["code"] == "version_already_exists"


async def test_yanked_release_cannot_be_republished_and_skips_github(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    """撤回保留不可变版本事实；同一 Release 必须改用新版本号。"""
    author = await create_test_user(
        db_session,
        "yanked_republish_author",
        "yanked-republish@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/yanked-republish/release-plugin",
    )
    token = await login(client, author.username)
    headers = {"Authorization": f"Bearer {token}"}
    release_url, _ = mock_github_release(
        asset_bytes=build_zip_with_metadata(b"v0.2.0"),
        tag="v0.2.0",
        owner="yanked-republish",
        repo="release-plugin",
    )

    published = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers=headers,
        json={"release_url": release_url, "channel": "stable"},
    )
    assert published.status_code == 201, published.text

    yanked = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/{published.json()['id']}/yank",
        headers=headers,
        json={"reason": "包文件打包不正确"},
    )
    assert yanked.status_code == 200, yanked.text
    respx.calls.reset()

    republish = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers=headers,
        json={"release_url": release_url, "channel": "stable"},
    )

    assert republish.status_code == 409
    assert republish.json()["code"] == "version_yanked_cannot_republish"
    assert "v0.2.0" in republish.json()["detail"]
    assert "新版本号" in republish.json()["detail"]
    assert len(respx.calls) == 0


async def test_committed_publish_retry_does_not_contact_github(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    """已提交请求的同 payload 重试应由本地状态快速收敛。"""
    author = await create_test_user(
        db_session,
        "retry_author",
        "retry-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/retry-author/retry-plugin",
        slug="retry-plugin",
    )
    token = await login(client, author.username)
    release_url = (
        "https://github.com/retry-author/retry-plugin/"
        "releases/tag/feature%2Fv1.0.0"
    )
    api_url = (
        "https://api.github.com/repos/retry-author/retry-plugin/"
        "releases/tags/feature%2Fv1.0.0"
    )
    package_sha = hashlib.sha256(b"retry-package").hexdigest()
    path = f"/api/v1/plugins/{plugin.id}/versions/publish-from-release"
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "release_url": release_url,
        "channel": "stable",
        "changelog": "first publish",
    }

    with respx.mock(assert_all_called=False) as router:
        metadata_route = router.get(api_url).mock(
            return_value=httpx.Response(
                200,
                json={
                    "tag_name": "feature/v1.0.0",
                    "html_url": release_url,
                    "target_commitish": "f" * 40,
                    "assets": [
                        {
                            "name": "retry-plugin.neko-plugin",
                            "browser_download_url": (
                                "https://github.com/retry-author/retry-plugin/"
                                "releases/download/feature%2Fv1.0.0/"
                                "retry-plugin.neko-plugin"
                            ),
                            "size": len(b"retry-package"),
                            "digest": f"sha256:{package_sha}",
                        }
                    ],
                },
            )
        )

        first = await client.post(path, headers=headers, json=payload)
        assert first.status_code == 201, first.text
        assert metadata_route.call_count == 1

        retry = await client.post(path, headers=headers, json=payload)

        assert retry.status_code == 409, retry.text
        assert retry.json()["code"] == "version_already_exists"
        assert metadata_route.call_count == 1


async def test_publish_from_release_publish_failed_on_github_5xx(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    """GitHub 持续返回 5xx → 502 release_publish_failed（重试 1 次后仍失败）。"""
    author = await create_test_user(db_session, "alice", "alice@example.com")
    plugin = await make_plugin(author=author, repo_url="https://github.com/alice/myplugin")
    token = await login(client, "alice")

    with respx.mock(assert_all_called=False) as router:
        router.get(
            "https://api.github.com/repos/alice/myplugin/releases/tags/v1.0.0"
        ).mock(return_value=httpx.Response(503))

        resp = await client.post(
            f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "release_url": "https://github.com/alice/myplugin/releases/tag/v1.0.0",
            },
        )
    assert resp.status_code == 502
    assert resp.json()["code"] == "release_publish_failed"


async def test_publish_from_release_maps_github_connect_timeout_to_502(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    """GitHub 连接超时必须是受控的发布失败，不能泄漏成 500。"""
    author = await create_test_user(
        db_session,
        "timeout_author",
        "timeout-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/timeout-author/timeout-plugin",
    )
    token = await login(client, author.username)

    with respx.mock(assert_all_called=False) as router:
        router.get(
            "https://api.github.com/repos/timeout-author/timeout-plugin/"
            "releases/tags/v1.0.0"
        ).mock(side_effect=httpx.ConnectTimeout("GitHub connect timed out"))

        response = await client.post(
            f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "release_url": (
                    "https://github.com/timeout-author/timeout-plugin/"
                    "releases/tag/v1.0.0"
                ),
            },
        )

    assert response.status_code == 502
    assert response.json()["code"] == "release_publish_failed"


async def test_publish_from_release_switches_is_latest(
    client: AsyncClient,
    db_session: AsyncSession,
    mock_github_release,
    make_plugin,
):
    """连发两个 stable 版本，旧的 is_latest 自动置 false（spec R3.13 / Property P1）。"""
    author = await create_test_user(db_session, "alice", "alice@example.com")
    plugin = await make_plugin(author=author, repo_url="https://github.com/alice/myplugin")
    token = await login(client, "alice")

    # v1.0.0
    a_bytes = build_zip_with_metadata(b"v1")
    url_a, _ = mock_github_release(
        asset_bytes=a_bytes, tag="v1.0.0", owner="alice", repo="myplugin"
    )
    r1 = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": url_a},
    )
    assert r1.status_code == 201

    # v1.1.0
    b_bytes = build_zip_with_metadata(b"v2")
    url_b, _ = mock_github_release(
        asset_bytes=b_bytes, tag="v1.1.0", owner="alice", repo="myplugin"
    )
    r2 = await client.post(
        f"/api/v1/plugins/{plugin.id}/versions/publish-from-release",
        headers={"Authorization": f"Bearer {token}"},
        json={"release_url": url_b},
    )
    assert r2.status_code == 201

    # 同 (plugin, channel='stable') 满足 is_latest=true AND yanked_at IS NULL
    # 的版本应当恰好为 1，且就是 v1.1.0
    rows = (
        await db_session.execute(
            select(Version).where(
                Version.plugin_id == plugin.id,
                Version.channel == "stable",
                Version.is_latest.is_(True),
            )
        )
    ).scalars().all()
    assert len(rows) == 1
    assert rows[0].version == "1.1.0"
