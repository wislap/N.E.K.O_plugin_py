from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.permission import (
    Permission,
    PermissionGroup,
    permission_group_inheritance,
    permission_group_items,
    user_permission_groups,
)
from app.models.user import User


MARKET_OWNER_ROLE = "market_owner"
AUTHORIZATION_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9._:-]{1,127}$")


async def export_authorization_manifest(db: AsyncSession) -> dict[str, Any]:
    """Export active Market RBAC as a flattened Auth authorization manifest."""
    permissions = list((await db.execute(
        select(Permission)
        .where(Permission.is_active.is_(True))
        .where(Permission.code.notin_(PermissionGroup.RETIRED_PERMISSION_CODES))
        .order_by(Permission.code.asc())
    )).scalars())
    groups = list((await db.execute(
        select(PermissionGroup)
        .where(PermissionGroup.is_active.is_(True))
        .where(PermissionGroup.code != "super_admin")
        .order_by(PermissionGroup.code.asc())
    )).scalars())
    invalid_codes = sorted({
        code
        for code in [
            *(permission.code for permission in permissions),
            *(group.code for group in groups),
        ]
        if not AUTHORIZATION_CODE_PATTERN.fullmatch(code)
    })
    if invalid_codes:
        raise ValueError(f"权限或角色代码不符合 Auth 规范: {', '.join(invalid_codes)}")
    if any(group.code == MARKET_OWNER_ROLE for group in groups):
        raise ValueError(f"本地角色代码 {MARKET_OWNER_ROLE} 与迁移保留角色冲突")

    active_permission_codes = {permission.code for permission in permissions}
    active_group_ids = {group.id for group in groups}
    group_by_id = {group.id: group for group in groups}
    direct_permissions: dict[int, set[str]] = defaultdict(set)
    direct_rows = await db.execute(
        select(permission_group_items.c.group_id, Permission.code)
        .join(Permission, Permission.id == permission_group_items.c.permission_id)
        .where(permission_group_items.c.group_id.in_(active_group_ids or {-1}))
        .where(Permission.is_active.is_(True))
    )
    for group_id, permission_code in direct_rows:
        if permission_code in active_permission_codes:
            direct_permissions[group_id].add(permission_code)

    parents_by_child: dict[int, set[int]] = defaultdict(set)
    for group in groups:
        if group.parent_id in active_group_ids:
            parents_by_child[group.id].add(group.parent_id)
    inheritance_rows = await db.execute(select(
        permission_group_inheritance.c.parent_group_id,
        permission_group_inheritance.c.child_group_id,
    ))
    for parent_id, child_id in inheritance_rows:
        if parent_id in active_group_ids and child_id in active_group_ids:
            parents_by_child[child_id].add(parent_id)

    def flattened_permissions(group_id: int, visiting: set[int] | None = None) -> set[str]:
        path = set() if visiting is None else set(visiting)
        if group_id in path:
            return set()
        path.add(group_id)
        result = set(direct_permissions[group_id])
        for parent_id in parents_by_child[group_id]:
            result.update(flattened_permissions(parent_id, path))
        return result

    role_codes_by_user: dict[int, set[str]] = defaultdict(set)
    assignment_rows = await db.execute(select(
        user_permission_groups.c.user_id,
        user_permission_groups.c.group_id,
    ))
    for user_id, group_id in assignment_rows:
        group = group_by_id.get(group_id)
        if group is not None:
            role_codes_by_user[user_id].add(group.code)

    users = list((await db.execute(
        select(User).where(User.deleted_at.is_(None)).order_by(User.id.asc())
    )).scalars())
    assignments: list[dict[str, Any]] = []
    unmapped: list[dict[str, Any]] = []
    for user in users:
        role_codes = set(role_codes_by_user[user.id])
        if user.is_admin:
            role_codes = {MARKET_OWNER_ROLE}
        if not role_codes:
            continue
        role_codes_list = sorted(role_codes)
        if user.auth_user_id:
            assignments.append({"authUserId": user.auth_user_id, "roleCodes": role_codes_list})
        else:
            unmapped.append({
                "marketUserId": user.id,
                "username": user.username,
                "roleCodes": role_codes_list,
            })

    roles = [{
        "code": group.code,
        "name": group.name,
        "description": group.description or "",
        "permissionCodes": sorted(flattened_permissions(group.id)),
    } for group in groups]
    all_permission_codes = sorted(active_permission_codes)
    roles.append({
        "code": MARKET_OWNER_ROLE,
        "name": "Market 所有者",
        "description": "插件市场全部管理权限",
        "permissionCodes": all_permission_codes,
    })
    roles.sort(key=lambda role: role["code"])
    assignments.sort(key=lambda assignment: assignment["authUserId"])

    return {
        "version": 1,
        "application": {
            "code": "market",
            "name": "N.E.K.O. Plugin Market",
            "description": "N.E.K.O. 插件市场",
        },
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "permissions": [{
            "code": permission.code,
            "name": permission.name,
            "description": permission.description or "",
        } for permission in permissions],
        "roles": roles,
        "assignments": assignments,
        "unmappedPrivilegedUsers": unmapped,
    }
