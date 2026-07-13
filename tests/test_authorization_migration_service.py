import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.permission import (
    Permission,
    PermissionGroup,
    permission_group_items,
    user_permission_groups,
)
from app.models.user import User
from app.services.authorization_migration_service import export_authorization_manifest


@pytest.mark.asyncio
async def test_export_manifest_flattens_roles_and_reports_unmapped_privileged_users(
    db_session: AsyncSession,
):
    review = Permission(code="plugin:review", name="审核插件", category="plugin", is_active=True)
    manage = Permission(code="plugin:manage", name="管理插件", category="plugin", is_active=True)
    retired = Permission(code="plugin:retired", name="已停用", category="plugin", is_active=False)
    parent = PermissionGroup(code="reviewer", name="审核员", level=100, is_active=True)
    child = PermissionGroup(code="plugin_admin", name="插件管理员", level=200, is_active=True)
    disabled = PermissionGroup(code="disabled_role", name="已停用角色", level=10, is_active=False)
    db_session.add_all([review, manage, retired, parent, child, disabled])
    await db_session.flush()
    child.parent_id = parent.id
    await db_session.execute(permission_group_items.insert(), [
        {"group_id": parent.id, "permission_id": review.id},
        {"group_id": child.id, "permission_id": manage.id},
        {"group_id": child.id, "permission_id": retired.id},
    ])

    owner = User(
        username="owner",
        email="owner@example.test",
        hashed_password="unused",
        auth_user_id="auth-owner",
        is_admin=True,
        is_active=True,
    )
    member = User(
        username="member",
        email="member@example.test",
        hashed_password="unused",
        auth_user_id="auth-member",
        is_admin=False,
        is_active=True,
    )
    unmapped = User(
        username="legacy-admin",
        email="legacy-admin@example.test",
        hashed_password="unused",
        is_admin=True,
        is_active=True,
    )
    ordinary = User(
        username="ordinary",
        email="ordinary@example.test",
        hashed_password="unused",
        is_admin=False,
        is_active=True,
    )
    db_session.add_all([owner, member, unmapped, ordinary])
    await db_session.flush()
    await db_session.execute(user_permission_groups.insert().values(user_id=member.id, group_id=child.id))
    await db_session.commit()

    manifest = await export_authorization_manifest(db_session)

    assert [permission["code"] for permission in manifest["permissions"]] == [
        "plugin:manage",
        "plugin:review",
    ]
    roles = {role["code"]: role for role in manifest["roles"]}
    assert roles["reviewer"]["permissionCodes"] == ["plugin:review"]
    assert roles["plugin_admin"]["permissionCodes"] == ["plugin:manage", "plugin:review"]
    assert roles["market_owner"]["permissionCodes"] == ["plugin:manage", "plugin:review"]
    assert manifest["assignments"] == [
        {"authUserId": "auth-member", "roleCodes": ["plugin_admin"]},
        {"authUserId": "auth-owner", "roleCodes": ["market_owner"]},
    ]
    assert manifest["unmappedPrivilegedUsers"] == [
        {"marketUserId": unmapped.id, "username": "legacy-admin", "roleCodes": ["market_owner"]},
    ]


@pytest.mark.asyncio
async def test_export_manifest_rejects_a_local_market_owner_role(db_session: AsyncSession):
    db_session.add(PermissionGroup(code="market_owner", name="冲突角色", is_active=True))
    await db_session.commit()

    with pytest.raises(ValueError, match="market_owner"):
        await export_authorization_manifest(db_session)


@pytest.mark.asyncio
async def test_export_manifest_rejects_non_canonical_codes(db_session: AsyncSession):
    db_session.add(Permission(code="Plugin:Review", name="错误代码", category="plugin", is_active=True))
    await db_session.commit()

    with pytest.raises(ValueError, match="Plugin:Review"):
        await export_authorization_manifest(db_session)
