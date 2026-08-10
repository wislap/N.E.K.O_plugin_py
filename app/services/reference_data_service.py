from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict

from sqlalchemy import func, inspect, select, table, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import quoted_name

from app.models.zone import Zone
from app.services.readiness_service import expected_migration_heads


class ProductionZone(TypedDict):
    name: str
    slug: str
    description: str
    icon: str
    color: str
    sort_order: int


PRODUCTION_ZONES: tuple[ProductionZone, ...] = (
    {
        "name": "游戏区",
        "slug": "game",
        "description": "游戏辅助、数据查询、攻略工具",
        "icon": "Gamepad2",
        "color": "#EF4444",
        "sort_order": 1,
    },
    {
        "name": "陪玩区",
        "slug": "companion",
        "description": "陪玩匹配、语音互动、社交工具",
        "icon": "Heart",
        "color": "#EC4899",
        "sort_order": 2,
    },
    {
        "name": "功能区",
        "slug": "function",
        "description": "实用工具、效率提升、系统增强",
        "icon": "Settings",
        "color": "#3B82F6",
        "sort_order": 3,
    },
    {
        "name": "娱乐区",
        "slug": "entertainment",
        "description": "趣味插件、休闲娱乐、互动玩法",
        "icon": "Sparkles",
        "color": "#8B5CF6",
        "sort_order": 4,
    },
    {
        "name": "工具区",
        "slug": "tool",
        "description": "开发工具、调试助手、管理工具",
        "icon": "Wrench",
        "color": "#10B981",
        "sort_order": 5,
    },
)

@dataclass(frozen=True)
class ReferenceDataResult:
    created_zones: int
    existing_zones: int


async def _add_missing_by_slug(
    db: AsyncSession,
    *,
    records: tuple[ProductionZone, ...],
) -> tuple[int, int]:
    created = 0
    existing = 0

    for record in records:
        by_slug = await db.scalar(select(Zone).where(Zone.slug == record["slug"]))
        if by_slug is not None:
            existing += 1
            continue

        by_name = await db.scalar(select(Zone).where(Zone.name == record["name"]))
        if by_name is not None:
            raise RuntimeError(
                f"refusing to create zones slug {record['slug']!r}: "
                f"name {record['name']!r} is already used by slug {by_name.slug!r}"
            )

        db.add(Zone(**record))
        await db.flush()
        created += 1

    return created, existing


async def _assert_safe_bootstrap_state(db: AsyncSession) -> None:
    migration_result = await db.execute(text("SELECT version_num FROM alembic_version"))
    current_heads = frozenset(str(value) for value in migration_result.scalars().all())
    expected_heads = expected_migration_heads()
    if current_heads != expected_heads:
        raise RuntimeError(
            "refusing to bootstrap a database outside the migration head: "
            f"current={sorted(current_heads)}, expected={sorted(expected_heads)}"
        )

    dialect_name = db.get_bind().dialect.name
    if dialect_name == "sqlite":
        integrity = await db.scalar(text("PRAGMA integrity_check"))
        if integrity != "ok":
            raise RuntimeError(f"database integrity check failed: {integrity}")
        foreign_key_rows = (await db.execute(text("PRAGMA foreign_key_check"))).all()
        if foreign_key_rows:
            raise RuntimeError(
                f"database foreign key check found {len(foreign_key_rows)} violation(s)"
            )
    elif dialect_name != "postgresql":
        raise RuntimeError(f"unsupported database dialect: {dialect_name}")

    connection = await db.connection()
    table_names = await connection.run_sync(
        lambda sync_connection: inspect(sync_connection).get_table_names()
    )
    allowed_nonempty_tables = {"alembic_version", "zones"}
    unexpected_nonempty: dict[str, int] = {}
    for table_name in table_names:
        if table_name in allowed_nonempty_tables:
            continue
        reflected_table = table(quoted_name(table_name, quote=True))
        count = await db.scalar(select(func.count()).select_from(reflected_table))
        if count:
            unexpected_nonempty[str(table_name)] = int(count)
    if unexpected_nonempty:
        raise RuntimeError(
            "refusing to bootstrap a database containing non-reference data: "
            f"{unexpected_nonempty}"
        )

    existing_zone_slugs = set((await db.execute(select(Zone.slug))).scalars())
    production_zone_slugs = {record["slug"] for record in PRODUCTION_ZONES}
    unexpected_zone_slugs = existing_zone_slugs - production_zone_slugs
    if unexpected_zone_slugs:
        raise RuntimeError(
            "refusing to bootstrap a database containing unknown zones: "
            f"{sorted(unexpected_zone_slugs)}"
        )


async def ensure_production_reference_data(db: AsyncSession) -> ReferenceDataResult:
    """Initialize a fresh database without overwriting operator changes."""
    await _assert_safe_bootstrap_state(db)
    created_zones, existing_zones = await _add_missing_by_slug(
        db,
        records=PRODUCTION_ZONES,
    )
    await db.commit()
    return ReferenceDataResult(
        created_zones=created_zones,
        existing_zones=existing_zones,
    )
