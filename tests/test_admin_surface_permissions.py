import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin import Plugin, PluginStatus
from app.models.system_setting import SystemSetting
from tests.conftest import create_test_user, grant_permission


pytestmark = pytest.mark.asyncio


async def login(client: AsyncClient, username: str, password: str = "Str0ngPass!42") -> str:
    return f"test-ory-token:{username}"


async def test_zone_admin_endpoints_require_admin(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "member", "zone-member@example.com")
    await create_test_user(db_session, "admin", "zone-admin@example.com", is_admin=True)

    member_token = await login(client, "member")
    admin_token = await login(client, "admin")

    public_list = await client.get("/api/v1/zones")
    assert public_list.status_code == 200

    create_params = {
        "name": "测试区",
        "slug": "test-zone",
        "description": "测试分区",
    }

    anonymous_create = await client.post("/api/v1/admin/zones", json=create_params)
    assert anonymous_create.status_code in {401, 403}

    member_create = await client.post(
        "/api/v1/admin/zones",
        headers={"Authorization": f"Bearer {member_token}"},
        json=create_params,
    )
    assert member_create.status_code == 403

    admin_create = await client.post(
        "/api/v1/admin/zones",
        headers={"Authorization": f"Bearer {admin_token}"},
        json=create_params,
    )
    assert admin_create.status_code == 201
    zone_id = admin_create.json()["id"]

    admin_delete = await client.delete(
        f"/api/v1/admin/zones/{zone_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_delete.status_code == 200


async def test_legacy_admin_paths_are_not_kept(client: AsyncClient):
    checks = [
        await client.get("/api/v1/users"),
        await client.post("/api/v1/categories", json={"name": "旧分类", "slug": "legacy-category"}),
        await client.post("/api/v1/signatures/admin/keys", json={"name": "legacy-key"}),
        await client.get("/api/v1/logs/stats"),
        await client.get("/api/v1/permissions/list"),
        await client.post("/api/v1/plugins/1/approve", json={"comment": "legacy"}),
    ]

    for response in checks:
        assert response.status_code in {404, 405}


async def test_admin_plugin_author_filter_keeps_snapshot_name_semantics(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    operator = await create_test_user(
        db_session,
        "plugin_filter_operator",
        "plugin-filter-operator@example.com",
    )
    author = await create_test_user(
        db_session,
        "current_author_name",
        "current-author-name@example.com",
    )
    await grant_permission(db_session, operator, "plugin:manage")
    plugin = await make_plugin(
        author=author,
        slug="snapshot-author-filter",
        name="Snapshot Author Filter",
    )
    plugin.author_name = "historical_author_snapshot"
    await db_session.commit()

    response = await client.get(
        "/api/v1/admin/plugins",
        params={"author": "historical_author_snapshot"},
        headers={"Authorization": f"Bearer {await login(client, operator.username)}"},
    )

    assert response.status_code == 200
    assert [item["slug"] for item in response.json()["items"]] == [
        "snapshot-author-filter"
    ]


async def test_plugin_manager_can_edit_plugin_metadata_and_featured_status(
    client: AsyncClient,
    db_session: AsyncSession,
    make_plugin,
):
    operator = await create_test_user(
        db_session,
        "plugin_metadata_operator",
        "plugin-metadata-operator@example.com",
    )
    author = await create_test_user(
        db_session,
        "plugin_metadata_author",
        "plugin-metadata-author@example.com",
    )
    await grant_permission(db_session, operator, "plugin:manage")
    plugin = await make_plugin(
        author=author,
        slug="editable-plugin",
        name="Editable Plugin",
    )
    plugin.description = "Original full description"
    plugin.short_description = "Original summary"
    await db_session.commit()

    token = await login(client, operator.username)
    detail_response = await client.get(
        f"/api/v1/admin/plugins/{plugin.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert detail_response.status_code == 200
    assert detail_response.json()["description"] == "Original full description"

    update_response = await client.put(
        f"/api/v1/admin/plugins/{plugin.id}",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "name": "Updated Plugin",
            "short_description": "Updated summary",
            "description": "Updated full description",
            "icon_url": "https://raw.githubusercontent.com/neko/updated-plugin/main/assets/icon.png",
            "repo_url": "https://github.com/neko/updated-plugin",
            "tags": ["tools", "featured"],
            "is_featured": True,
        },
    )
    assert update_response.status_code == 200
    assert update_response.json()["is_featured"] == 1
    assert update_response.json()["description"] == "Updated full description"

    await db_session.refresh(plugin)
    assert plugin.name == "Updated Plugin"
    assert plugin.short_description == "Updated summary"
    assert plugin.description == "Updated full description"
    assert plugin.tags == ["tools", "featured"]
    assert plugin.is_featured == 1

    cross_repository_icon = await client.put(
        f"/api/v1/admin/plugins/{plugin.id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"icon_url": "https://raw.githubusercontent.com/other/repository/main/icon.png"},
    )
    assert cross_repository_icon.status_code == 422

    plain_user = await create_test_user(
        db_session,
        "plugin_metadata_plain",
        "plugin-metadata-plain@example.com",
    )
    denied_response = await client.put(
        f"/api/v1/admin/plugins/{plugin.id}",
        headers={"Authorization": f"Bearer {await login(client, plain_user.username)}"},
        json={"is_featured": False},
    )
    assert denied_response.status_code == 403


async def test_zone_management_permission_allows_non_admin_operator(
    client: AsyncClient,
    db_session: AsyncSession,
):
    operator = await create_test_user(db_session, "zone_operator", "zone-operator@example.com")
    await create_test_user(db_session, "zone_plain", "zone-plain@example.com")
    await grant_permission(db_session, operator, "plugin:zone")

    operator_token = await login(client, operator.username)
    plain_token = await login(client, "zone_plain")

    plain_create = await client.post(
        "/api/v1/admin/zones",
        headers={"Authorization": f"Bearer {plain_token}"},
        json={
            "name": "普通用户分区",
            "slug": "plain-zone",
        },
    )
    assert plain_create.status_code == 403

    plain_list = await client.get(
        "/api/v1/admin/zones",
        headers={"Authorization": f"Bearer {plain_token}"},
    )
    assert plain_list.status_code == 403

    operator_create = await client.post(
        "/api/v1/admin/zones",
        headers={"Authorization": f"Bearer {operator_token}"},
        json={
            "name": "权限分区",
            "slug": "operator-zone",
            "description": "由分区管理员创建",
        },
    )
    assert operator_create.status_code == 201
    assert operator_create.json()["slug"] == "operator-zone"

    operator_list = await client.get(
        "/api/v1/admin/zones",
        headers={"Authorization": f"Bearer {operator_token}"},
    )
    assert operator_list.status_code == 200
    assert operator_list.json()[0]["id"] == operator_create.json()["id"]


async def test_category_management_permission_allows_non_admin_operator(
    client: AsyncClient,
    db_session: AsyncSession,
):
    operator = await create_test_user(db_session, "category_operator", "category-operator@example.com")
    await create_test_user(db_session, "category_plain", "category-plain@example.com")
    await grant_permission(db_session, operator, "plugin:category")

    operator_token = await login(client, operator.username)
    plain_token = await login(client, "category_plain")

    plain_create = await client.post(
        "/api/v1/admin/categories",
        headers={"Authorization": f"Bearer {plain_token}"},
        json={
            "name": "普通分类",
            "slug": "plain-category",
        },
    )
    assert plain_create.status_code == 403

    operator_create = await client.post(
        "/api/v1/admin/categories",
        headers={"Authorization": f"Bearer {operator_token}"},
        json={
            "name": "权限分类",
            "slug": "operator-category",
            "description": "由分类管理员创建",
        },
    )
    assert operator_create.status_code == 201
    assert operator_create.json()["slug"] == "operator-category"


async def test_market_local_permission_management_endpoints_are_removed(
    client: AsyncClient,
):
    checks = [
        await client.get("/api/v1/admin/permissions/list"),
        await client.get("/api/v1/admin/permissions/groups"),
        await client.post("/api/v1/admin/permissions/create", json={}),
        await client.post("/api/v1/admin/permissions/groups/create", json={}),
        await client.post("/api/v1/admin/permissions/users/1/assign", json={}),
    ]

    for response in checks:
        assert response.status_code in {404, 405}


async def test_settings_and_logs_require_permissions(
    client: AsyncClient,
    db_session: AsyncSession,
):
    await create_test_user(db_session, "member", "settings-member@example.com")
    await create_test_user(db_session, "admin", "settings-admin@example.com", is_admin=True)

    member_token = await login(client, "member")
    admin_token = await login(client, "admin")
    db_session.add(
        SystemSetting(
            key="market_notice",
            value="",
            group="general",
            description="市场公告",
        )
    )
    await db_session.commit()

    member_settings = await client.get(
        "/api/v1/admin/settings",
        headers={"Authorization": f"Bearer {member_token}"},
    )
    assert member_settings.status_code == 403

    admin_init = await client.post(
        "/api/v1/admin/settings/init",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_init.status_code == 405

    admin_settings = await client.get(
        "/api/v1/admin/settings",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_settings.status_code == 200
    assert isinstance(admin_settings.json()["settings"], list)

    member_update = await client.put(
        "/api/v1/admin/settings/market_notice",
        headers={"Authorization": f"Bearer {member_token}"},
        json={"value": "维护公告"},
    )
    assert member_update.status_code == 403

    admin_update = await client.put(
        "/api/v1/admin/settings/market_notice",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"value": "维护公告"},
    )
    assert admin_update.status_code == 200
    assert admin_update.json()["key"] == "market_notice"

    member_logs = await client.get(
        "/api/v1/admin/logs/stats",
        headers={"Authorization": f"Bearer {member_token}"},
    )
    assert member_logs.status_code == 403

    admin_logs = await client.get(
        "/api/v1/admin/logs/stats",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_logs.status_code == 200


async def test_signature_management_permission_allows_non_admin_operator(
    client: AsyncClient,
    db_session: AsyncSession,
):
    operator = await create_test_user(db_session, "signature_operator", "signature-operator@example.com")
    await create_test_user(db_session, "signature_plain", "signature-plain@example.com")
    await grant_permission(db_session, operator, "plugin:signature")

    operator_token = await login(client, operator.username)
    plain_token = await login(client, "signature_plain")

    plain_keys = await client.get(
        "/api/v1/admin/signatures/keys",
        headers={"Authorization": f"Bearer {plain_token}"},
    )
    assert plain_keys.status_code == 403

    operator_create = await client.post(
        "/api/v1/admin/signatures/keys",
        headers={"Authorization": f"Bearer {operator_token}"},
        json={"name": "测试签名密钥", "set_as_default": True},
    )
    assert operator_create.status_code == 201
    assert operator_create.json()["name"] == "测试签名密钥"

    operator_keys = await client.get(
        "/api/v1/admin/signatures/keys",
        headers={"Authorization": f"Bearer {operator_token}"},
    )
    assert operator_keys.status_code == 200
    assert operator_keys.json()[0]["name"] == "测试签名密钥"


async def test_dashboard_stats_are_scoped_by_permission(
    client: AsyncClient,
    db_session: AsyncSession,
):
    owner = await create_test_user(db_session, "dash_owner", "dash-owner@example.com")
    reviewer = await create_test_user(db_session, "dash_reviewer", "dash-reviewer@example.com")
    user_operator = await create_test_user(db_session, "dash_user_operator", "dash-users@example.com")
    await create_test_user(db_session, "dash_plain", "dash-plain@example.com")
    await create_test_user(db_session, "dash_admin", "dash-admin@example.com", is_admin=True)
    await grant_permission(db_session, reviewer, "plugin:review")
    await grant_permission(db_session, user_operator, "system:user")

    db_session.add_all([
        Plugin(
            name="Approved Dashboard Plugin",
            slug="approved-dashboard-plugin",
            author_id=owner.id,
            author_name=owner.username,
            status=PluginStatus.APPROVED,
        ),
    ])
    await db_session.commit()

    plain_token = await login(client, "dash_plain")
    reviewer_token = await login(client, reviewer.username)
    user_operator_token = await login(client, user_operator.username)
    admin_token = await login(client, "dash_admin")

    plain_response = await client.get(
        "/api/v1/admin/dashboard/stats",
        headers={"Authorization": f"Bearer {plain_token}"},
    )
    assert plain_response.status_code == 403

    reviewer_response = await client.get(
        "/api/v1/admin/dashboard/stats",
        headers={"Authorization": f"Bearer {reviewer_token}"},
    )
    assert reviewer_response.status_code == 200
    reviewer_stats = reviewer_response.json()
    assert reviewer_stats["totalUsers"] == 0
    assert reviewer_stats["totalPlugins"] == 1
    assert reviewer_stats["pendingPlugins"] == 0
    assert reviewer_stats["approvedPlugins"] == 1
    assert reviewer_stats["rejectedPlugins"] == 0

    user_operator_response = await client.get(
        "/api/v1/admin/dashboard/stats",
        headers={"Authorization": f"Bearer {user_operator_token}"},
    )
    assert user_operator_response.status_code == 200
    user_stats = user_operator_response.json()
    assert user_stats["totalUsers"] == 5
    assert user_stats["totalPlugins"] == 0

    admin_response = await client.get(
        "/api/v1/admin/dashboard/stats",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_response.status_code == 200
    admin_stats = admin_response.json()
    assert admin_stats["totalUsers"] == 5
    assert admin_stats["totalPlugins"] == 1
