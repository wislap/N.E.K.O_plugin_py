import asyncio
import base64

import httpx
import pytest
import respx
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Plugin, PluginSignature, ServerKeyPair, Version, Zone
from app.models.plugin import PluginStatus
from app.services.repository_readme_service import RepositoryReadmeService
from app.services.signature_service import SignatureService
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
    slug: str = "plugin-permissions",
    icon_url: str | None = None,
) -> dict:
    repo_slug = slug.replace("-", "_")
    draft_response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={
            "repo_url": f"https://github.com/neko/n.e.k.o_plugin_{repo_slug}",
            "plugin_name": "Plugin Permissions",
            "plugin_slug": repo_slug,
            "description": "Permission checks",
            "short_description": "Permission checks",
            "icon_url": icon_url,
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
        json={"summary": "Ready", "force": True},
    )
    assert approve_response.status_code == 200
    plugin_id = approve_response.json()["plugin_id"]
    plugin_response = await client.get(f"/api/v1/plugins/{plugin_id}")
    assert plugin_response.status_code == 200
    return plugin_response.json()


async def test_submission_icon_is_stored_and_published_from_plugin_information(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "icon_owner", "icon-owner@example.com")
    await create_test_user(db_session, "icon_reviewer", "icon-reviewer@example.com", is_admin=True)

    plugin = await create_plugin(
        client,
        db_session,
        await login(client, "icon_owner"),
        await login(client, "icon_reviewer"),
        "icon_submission",
        icon_url=(
            "https://raw.githubusercontent.com/neko/"
            "n.e.k.o_plugin_icon_submission/main/assets/icon.png"
        ),
    )

    assert plugin["icon_url"] == (
        "https://raw.githubusercontent.com/neko/"
        "n.e.k.o_plugin_icon_submission/main/assets/icon.png"
    )

    invalid_icon = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={"Authorization": f"Bearer {await login(client, 'icon_owner')}"},
        json={
            "repo_url": "https://github.com/neko/n.e.k.o_plugin_invalid_icon",
            "plugin_name": "Invalid icon",
            "plugin_slug": "invalid_icon",
            "icon_url": "https://raw.githubusercontent.com/other/repository/main/icon.png",
        },
    )
    assert invalid_icon.status_code == 422


async def test_public_plugin_detail_matches_for_id_and_slug(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "slug_detail_author",
        "slug-detail-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/neko/n.e.k.o_plugin_slug_detail",
        slug="slug_detail",
        name="Slug Detail",
    )
    plugin_id = plugin.id
    plugin_slug = plugin.slug
    db_session.expunge_all()

    by_id = await client.get(f"/api/v1/plugins/{plugin_id}")
    by_slug = await client.get(f"/api/v1/plugins/slug/{plugin_slug}")

    assert by_id.status_code == 200
    assert by_slug.status_code == 200
    for field in ("categories", "author", "zone_slug", "ai_rating", "admin_rating"):
        assert by_slug.json()[field] == by_id.json()[field]


async def test_public_plugin_lists_include_full_description(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "list_description_author",
        "list-description-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/neko/n.e.k.o_plugin_list_description",
        slug="list_description",
        name="List Description",
    )
    plugin.description = "The complete plugin description returned to list views."
    plugin.short_description = "Short list summary."
    await db_session.commit()

    for path in ("/api/v1/plugins", "/api/v1/plugins/popular", "/api/v1/plugins/newest"):
        response = await client.get(path)

        assert response.status_code == 200
        payload = response.json()
        items = payload["items"] if path == "/api/v1/plugins" else payload
        item = next(entry for entry in items if entry["id"] == plugin.id)
        assert item["description"] == plugin.description
        assert item["short_description"] == plugin.short_description

    owner_token = await login(client, author.username)
    mine = await client.get(
        "/api/v1/plugins/mine",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert mine.status_code == 200
    mine_item = next(entry for entry in mine.json() if entry["id"] == plugin.id)
    assert "description" not in mine_item

    admin = await create_test_user(
        db_session,
        "list_description_admin",
        "list-description-admin@example.com",
        is_admin=True,
    )
    admin_list = await client.get(
        "/api/v1/admin/plugins",
        headers={"Authorization": f"Bearer {await login(client, admin.username)}"},
    )
    assert admin_list.status_code == 200
    admin_item = next(
        entry for entry in admin_list.json()["items"] if entry["id"] == plugin.id
    )
    assert "description" not in admin_item

    oversized_update = await client.put(
        f"/api/v1/plugins/{plugin.id}",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"description": "x" * 20_001},
    )
    assert oversized_update.status_code == 422


async def test_public_market_stats_aggregate_all_approved_plugins(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    first_author = await create_test_user(
        db_session,
        "stats_first_author",
        "stats-first@example.com",
    )
    second_author = await create_test_user(
        db_session,
        "stats_second_author",
        "stats-second@example.com",
    )
    plugins = [
        await make_plugin(author=first_author, slug="stats_one"),
        await make_plugin(author=first_author, slug="stats_two"),
        await make_plugin(author=second_author, slug="stats_three"),
    ]
    plugins[0].download_count = 2
    plugins[1].download_count = 5
    plugins[2].download_count = 11
    hidden = await make_plugin(author=second_author, slug="stats_hidden")
    hidden.status = PluginStatus.DISABLED
    hidden.download_count = 1000
    await db_session.commit()

    response = await client.get("/api/v1/plugins/stats")

    assert response.status_code == 200
    assert response.json() == {
        "total_plugins": 3,
        "total_downloads": 18,
        "active_developers": 2,
        "new_plugins_this_week": 3,
    }


async def test_public_catalog_filters_and_pages_on_the_server(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "catalog_query_author",
        "catalog-query@example.com",
    )
    game = Zone(name="Game", slug="game", sort_order=1)
    tool = Zone(name="Tool", slug="tool", sort_order=2)
    db_session.add_all([game, tool])
    await db_session.commit()

    featured = await make_plugin(author=author, slug="catalog_featured", name="Featured")
    featured.zone_id = game.id
    featured.is_featured = 1
    featured.download_count = 5
    popular = await make_plugin(author=author, slug="catalog_popular", name="Popular")
    popular.zone_id = game.id
    popular.download_count = 50
    tagged = await make_plugin(author=author, slug="catalog_tagged", name="Tagged")
    tagged.zone_id = tool.id
    tagged.tags = ["needle-tag", "工具"]
    literal_wildcard = await make_plugin(
        author=author,
        slug="catalog_literal_wildcard",
        name="Literal wildcard",
    )
    literal_wildcard.tags = ["100% ready"]
    await db_session.commit()

    game_page = await client.get(
        "/api/v1/plugins",
        params={"zone": "game", "sort_by": "catalog", "page": 1, "page_size": 2},
    )
    tagged_search = await client.get(
        "/api/v1/plugins",
        params={"q": "needle-tag", "page_size": 9},
    )
    translated_tag_search = await client.get(
        "/api/v1/plugins",
        params={"q": "工具", "page_size": 9},
    )
    author_search = await client.get(
        "/api/v1/plugins",
        params={"q": "catalog_query_author", "page_size": 9},
    )
    literal_wildcard_search = await client.get(
        "/api/v1/plugins",
        params={"q": "%", "page_size": 9},
    )

    assert game_page.status_code == 200
    assert [item["slug"] for item in game_page.json()["items"]] == [
        "catalog_featured",
        "catalog_popular",
    ]
    assert game_page.json()["total"] == 2
    assert tagged_search.status_code == 200
    assert [item["slug"] for item in tagged_search.json()["items"]] == [
        "catalog_tagged",
    ]
    assert [item["slug"] for item in translated_tag_search.json()["items"]] == [
        "catalog_tagged",
    ]
    assert {item["slug"] for item in author_search.json()["items"]} == {
        "catalog_featured",
        "catalog_popular",
        "catalog_tagged",
        "catalog_literal_wildcard",
    }
    assert [item["slug"] for item in literal_wildcard_search.json()["items"]] == [
        "catalog_literal_wildcard",
    ]


async def test_public_plugin_repository_readme_uses_approved_commit_and_cache(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session, "readme_source_author", "readme-source-author@example.com"
    )
    await create_test_user(
        db_session, "readme_source_admin", "readme-source-admin@example.com", is_admin=True
    )
    plugin = await create_plugin(
        client,
        db_session,
        await login(client, "readme_source_author"),
        await login(client, "readme_source_admin"),
        "readme_source_author",
    )
    approved_commit = "0" * 40
    content = "# README from the approved commit\n"

    def respond(_request: httpx.Request) -> httpx.Response:
        assert db_session.in_transaction() is False
        return httpx.Response(
            200,
            json={"content": base64.b64encode(content.encode()).decode()},
        )

    with respx.mock(assert_all_called=True) as github:
        route = github.get(
            "https://api.github.com/repos/neko/n.e.k.o_plugin_readme_source_author/readme",
            params={"ref": approved_commit},
        ).mock(side_effect=respond)

        first = await client.get(f"/api/v1/plugins/{plugin['id']}/readme")
        second = await client.get(f"/api/v1/plugins/{plugin['id']}/readme")

    assert route.call_count == 1
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == {
        "availability": "available",
        "content": content,
        "repository_url": "https://github.com/neko/n.e.k.o_plugin_readme_source_author",
        "source_ref": approved_commit,
    }
    assert second.json() == first.json()


async def test_public_plugin_repository_readme_distinguishes_missing_and_temporary_failure(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "readme_failure_author",
        "readme-failure-author@example.com",
    )
    missing_plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/neko/n.e.k.o_plugin_readme_missing",
        slug="readme_missing",
        name="README Missing",
    )
    temporary_plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/neko/n.e.k.o_plugin_readme_temporary",
        slug="readme_temporary",
        name="README Temporary",
    )
    missing_commit = "1" * 40
    temporary_commit = "2" * 40
    db_session.add_all(
        [
            Version(
                plugin_id=missing_plugin.id,
                version="1.0.0",
                channel="stable",
                is_latest=True,
                source_repo_url=missing_plugin.repo_url,
                source_commit=missing_commit,
            ),
            Version(
                plugin_id=temporary_plugin.id,
                version="1.0.0",
                channel="stable",
                is_latest=True,
                source_repo_url=temporary_plugin.repo_url,
                source_commit=temporary_commit,
            ),
        ]
    )
    await db_session.commit()
    missing_plugin_id = missing_plugin.id
    temporary_plugin_id = temporary_plugin.id

    with respx.mock(assert_all_called=True) as github:
        github.get(
            "https://api.github.com/repos/neko/n.e.k.o_plugin_readme_missing/readme",
            params={"ref": missing_commit},
        ).mock(return_value=httpx.Response(404, json={"message": "Not Found"}))
        github.get(
            "https://api.github.com/repos/neko/n.e.k.o_plugin_readme_temporary/readme",
            params={"ref": temporary_commit},
        ).mock(return_value=httpx.Response(503, json={"message": "Unavailable"}))

        missing = await client.get(f"/api/v1/plugins/{missing_plugin_id}/readme")
        temporary = await client.get(f"/api/v1/plugins/{temporary_plugin_id}/readme")

    assert missing.status_code == 200
    assert missing.json()["availability"] == "missing"
    assert temporary.status_code == 200
    assert temporary.json()["availability"] == "temporarily_unavailable"


async def test_repository_readme_fetch_survives_cancelled_waiter_and_releases_inflight(
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "readme_cancel_author",
        "readme-cancel-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/neko/n.e.k.o_plugin_readme_cancel",
        slug="readme_cancel",
        name="README Cancel",
    )
    source_commit = "3" * 40
    db_session.add(
        Version(
            plugin_id=plugin.id,
            version="1.0.0",
            channel="stable",
            is_latest=True,
            source_repo_url=plugin.repo_url,
            source_commit=source_commit,
        )
    )
    await db_session.commit()
    plugin_id = plugin.id

    class BlockingRouter:
        def __init__(self) -> None:
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.call_count = 0

        async def get(self, *_args, **_kwargs) -> httpx.Response:
            self.call_count += 1
            self.started.set()
            await self.release.wait()
            return httpx.Response(
                200,
                request=httpx.Request("GET", "https://api.github.com/readme"),
                json={
                    "content": base64.b64encode(
                        b"# completed after cancellation\n"
                    ).decode()
                },
            )

    router = BlockingRouter()
    service = RepositoryReadmeService(
        router=router,  # type: ignore[arg-type]
        max_cache_entries=1,
    )
    waiter = asyncio.create_task(service.get_for_public_plugin(db_session, plugin))

    await router.started.wait()
    background_fetch = next(iter(service._inflight.values()))
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter

    router.release.set()
    completed = await background_fetch

    assert completed.availability == "available"
    assert service._inflight == {}

    refreshed_plugin = await db_session.get(Plugin, plugin_id)
    assert refreshed_plugin is not None
    cached = await service.get_for_public_plugin(db_session, refreshed_plugin)

    assert cached == completed
    assert router.call_count == 1


async def test_public_plugin_list_rejects_unknown_sort_field_with_422(
    client: AsyncClient,
):
    response = await client.get(
        "/api/v1/plugins",
        params={"sort_by": "not_a_real_field"},
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "sort_by"]


async def test_unknown_full_signature_verification_is_a_safe_negative(
    client: AsyncClient,
):
    response = await client.post(
        "/api/v1/signatures/verify",
        params={
            "plugin_name": "Unknown plugin",
            "version": "9.9.9",
            "author": "nobody",
            "repo_url": "https://github.com/nobody/unknown",
            "signature": "not-a-real-signature",
        },
        json=[{"path": "plugin.py", "content": "pass\n"}],
    )

    assert response.status_code == 200
    assert response.json() == {
        "valid": False,
        "message": "未找到匹配的签名记录",
        "files_hash": None,
        "expected_hash": None,
        "hash_match": False,
        "signature_info": None,
    }


async def test_full_signature_verification_contracts(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    author = await create_test_user(
        db_session,
        "signature_contract_author",
        "signature-contract-author@example.com",
    )
    plugin = await make_plugin(
        author=author,
        repo_url="https://github.com/neko/n.e.k.o_plugin_signature_contract",
        slug="signature_contract",
        name="Signature Contract",
    )
    service = SignatureService()
    keypair = await service.create_keypair(
        db_session,
        name="signature-contract-key",
    )
    files = [{"path": "plugin.py", "content": "VALUE = 1\n"}]
    signed = service.crypto_service.sign_plugin(
        private_key_pem=keypair.private_key_encrypted,
        plugin_name=plugin.name,
        version="1.0.0",
        author=author.username,
        repo_url=plugin.repo_url,
        files=files,
    )
    record = PluginSignature(
        plugin_id=plugin.id,
        keypair_id=keypair.id,
        signature=signed["signature"],
        files_hash=signed["files_hash"],
        files_md5=signed["files_md5"],
        payload=signed["payload"],
        plugin_name=plugin.name,
        version="1.0.0",
        author=author.username,
        repo_url=plugin.repo_url,
        is_valid=True,
    )
    db_session.add(record)
    await db_session.commit()

    params = {
        "plugin_name": plugin.name,
        "version": "1.0.0",
        "author": author.username,
        "repo_url": plugin.repo_url,
        "signature": signed["signature"],
    }
    valid = await client.post("/api/v1/signatures/verify", params=params, json=files)
    tampered = await client.post(
        "/api/v1/signatures/verify",
        params=params,
        json=[{"path": "plugin.py", "content": "VALUE = 2\n"}],
    )
    record.is_valid = False
    await db_session.commit()
    revoked = await client.post("/api/v1/signatures/verify", params=params, json=files)

    assert valid.status_code == 200
    assert valid.json()["valid"] is True
    assert valid.json()["hash_match"] is True
    assert tampered.status_code == 200
    assert tampered.json()["valid"] is False
    assert tampered.json()["hash_match"] is False
    assert revoked.status_code == 200
    assert revoked.json()["valid"] is False
    assert revoked.json()["expected_hash"] is None
    assert revoked.json()["hash_match"] is False


async def test_submission_timestamps_include_an_explicit_utc_offset(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(
        db_session,
        "timestamp_owner",
        "timestamp-owner@example.com",
    )
    response = await client.post(
        "/api/v1/review/submissions/drafts",
        headers={"Authorization": "Bearer test-ory-token:timestamp_owner"},
        json={
            "repo_url": "https://github.com/neko/n.e.k.o_plugin_timestamp_contract",
            "plugin_name": "Timestamp Contract",
            "plugin_slug": "timestamp_contract",
        },
    )

    assert response.status_code == 201
    for field in ("created_at", "updated_at"):
        assert response.json()[field].endswith(("Z", "+00:00"))
    assert response.json()["current_snapshot"]["created_at"].endswith(
        ("Z", "+00:00")
    )

    detail = await client.get(
        f"/api/v1/review/submissions/{response.json()['id']}",
        headers={"Authorization": "Bearer test-ory-token:timestamp_owner"},
    )
    assert detail.status_code == 200
    assert detail.json()["snapshots"][0]["created_at"].endswith(("Z", "+00:00"))
    assert detail.json()["events"][0]["created_at"].endswith(("Z", "+00:00"))


async def test_plugin_update_delete_require_owner_or_admin(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "owner", "plugin-owner@example.com")
    await create_test_user(db_session, "other", "plugin-other@example.com")
    await create_test_user(db_session, "admin", "plugin-admin@example.com", is_admin=True)

    owner_token = await login(client, "owner")
    other_token = await login(client, "other")
    admin_token = await login(client, "admin")
    plugin = await create_plugin(client, db_session, owner_token, admin_token)

    other_update = await client.put(
        f"/api/v1/plugins/{plugin['id']}",
        headers={"Authorization": f"Bearer {other_token}"},
        json={"name": "Taken over"},
    )
    assert other_update.status_code == 403

    owner_update = await client.put(
        f"/api/v1/plugins/{plugin['id']}",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"name": "Owner renamed"},
    )
    assert owner_update.status_code == 200
    assert owner_update.json()["name"] == "Owner renamed"

    other_delete = await client.delete(
        f"/api/v1/plugins/{plugin['id']}",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert other_delete.status_code == 403

    admin_delete = await client.delete(
        f"/api/v1/plugins/{plugin['id']}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_delete.status_code == 200


async def test_signature_key_management_requires_admin(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "member", "signature-member@example.com")
    await create_test_user(db_session, "admin", "signature-admin@example.com", is_admin=True)

    member_token = await login(client, "member")
    admin_token = await login(client, "admin")

    anonymous_create = await client.post(
        "/api/v1/admin/signatures/keys",
        json={"name": "release-key", "set_as_default": True},
    )
    assert anonymous_create.status_code in {401, 403}

    member_create = await client.post(
        "/api/v1/admin/signatures/keys",
        headers={"Authorization": f"Bearer {member_token}"},
        json={"name": "release-key", "set_as_default": True},
    )
    assert member_create.status_code == 403

    admin_create = await client.post(
        "/api/v1/admin/signatures/keys",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"name": "release-key", "set_as_default": True},
    )
    assert admin_create.status_code == 201
    keypair_id = admin_create.json()["id"]

    public_keys = await client.get("/api/v1/signatures/public-keys")
    assert public_keys.status_code == 200
    assert len(public_keys.json()) == 1

    member_list = await client.get(
        "/api/v1/admin/signatures/keys",
        headers={"Authorization": f"Bearer {member_token}"},
    )
    assert member_list.status_code == 403

    admin_deactivate = await client.post(
        f"/api/v1/admin/signatures/keys/{keypair_id}/deactivate",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_deactivate.status_code == 200


async def test_default_keypair_switch_rolls_back_when_insert_fails(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    await create_test_user(db_session, "signature_atomic_admin", "signature-atomic-admin@example.com", is_admin=True)
    admin_token = await login(client, "signature_atomic_admin")

    initial_response = await client.post(
        "/api/v1/admin/signatures/keys",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"name": "stable-default", "set_as_default": True},
    )
    assert initial_response.status_code == 201
    initial_keypair_id = initial_response.json()["id"]

    def fail_add_keypair(*args, **kwargs):
        raise RuntimeError("key insert boom")

    monkeypatch.setattr(SignatureService, "_add_keypair", fail_add_keypair)

    with pytest.raises(RuntimeError, match="key insert boom"):
        await client.post(
            "/api/v1/admin/signatures/keys",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"name": "broken-default", "set_as_default": True},
        )

    initial_keypair = await db_session.get(ServerKeyPair, initial_keypair_id)
    assert initial_keypair is not None
    assert initial_keypair.is_default is True
    assert await db_session.scalar(
        select(ServerKeyPair.id).where(ServerKeyPair.name == "broken-default")
    ) is None
