from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from datetime import datetime

import pytest
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.database import Base
import app.models  # noqa: F401
from app.services.postgresql_data_migration import migrate_sqlite_to_postgresql


POSTGRES_TEST_DATABASE_URL = os.environ.get("POSTGRES_TEST_DATABASE_URL")


def _run_migrations(database_url: str) -> None:
    environment = {
        **os.environ,
        "DATABASE_URL": database_url,
        "ENVIRONMENT": "development",
        "DEV_AUTO_CREATE_TABLES": "false",
    }
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


async def _reset_postgresql_schema(database_url: str) -> None:
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("DROP SCHEMA public CASCADE"))
            await connection.execute(text("CREATE SCHEMA public"))
    finally:
        await engine.dispose()


async def _seed_source(database_url: str, *, invalid_setting: bool = False) -> None:
    engine = create_async_engine(database_url)
    now = datetime(2026, 8, 10, 12, 0, 0)
    tables = Base.metadata.tables
    try:
        async with engine.begin() as connection:
            await connection.execute(text("PRAGMA foreign_keys=ON"))
            await connection.execute(
                insert(tables["categories"]),
                [{"id": 1, "name": "工具", "slug": "tools"}],
            )
            await connection.execute(
                insert(tables["system_settings"]),
                [
                    {
                        "id": 2,
                        "key": "x" * (101 if invalid_setting else 10),
                        "value": "value",
                        "is_encrypted": False,
                        "group": "general",
                        "created_at": now,
                        "updated_at": now,
                    }
                ],
            )
            if invalid_setting:
                return
            await connection.execute(
                insert(tables["zones"]),
                [
                    {
                        "id": 5,
                        "name": "游戏区",
                        "slug": "game",
                        "sort_order": 1,
                        "created_at": now,
                        "updated_at": now,
                    }
                ],
            )
            await connection.execute(
                insert(tables["users"]),
                [
                    {
                        "id": 10,
                        "username": "migration-user",
                        "email": "migration@example.com",
                        "is_active": True,
                        "must_change_password": False,
                        "created_at": now,
                        "updated_at": now,
                    }
                ],
            )
            await connection.execute(
                insert(tables["permission_groups"]),
                [
                    {
                        "id": 20,
                        "code": "root",
                        "name": "Root",
                        "parent_id": None,
                        "level": 100,
                        "is_active": True,
                        "is_system": True,
                        "created_at": now,
                        "updated_at": now,
                    },
                    {
                        "id": 21,
                        "code": "child",
                        "name": "Child",
                        "parent_id": 20,
                        "level": 10,
                        "is_active": True,
                        "is_system": False,
                        "created_at": now,
                        "updated_at": now,
                    },
                ],
            )
            await connection.execute(
                insert(tables["plugins"]),
                [
                    {
                        "id": 30,
                        "name": "Migration Plugin",
                        "slug": "migration-plugin",
                        "author_id": 10,
                        "author_name": "migration-user",
                        "zone_id": 5,
                        "tags": ["工具", "迁移"],
                        "download_count": 3,
                        "likes": 2,
                        "rating_average": 4.5,
                        "rating_count": 1,
                        "status": "APPROVED",
                        "is_featured": 0,
                        "created_at": now,
                        "updated_at": now,
                    }
                ],
            )
            await connection.execute(
                insert(tables["plugin_submissions"]),
                [
                    {
                        "id": 40,
                        "plugin_id": 30,
                        "author_id": 10,
                        "status": "IN_REVIEW",
                        "created_at": now,
                        "updated_at": now,
                        "submitted_at": now,
                    }
                ],
            )
            await connection.execute(
                insert(tables["plugin_submission_snapshots"]),
                [
                    {
                        "id": 50,
                        "submission_id": 40,
                        "revision_number": 1,
                        "repo_url": "https://github.com/example/plugin",
                        "plugin_name": "Migration Plugin",
                        "plugin_slug": "migration-plugin",
                        "tags": ["工具"],
                        "metadata": {"source": "sqlite"},
                        "created_at": now,
                    }
                ],
            )
            await connection.execute(
                insert(tables["plugin_review_cases"]),
                [
                    {
                        "id": 60,
                        "submission_id": 40,
                        "snapshot_id": 50,
                        "status": "OPEN",
                        "state_version": 1,
                        "opened_by": 10,
                        "opened_at": now,
                    }
                ],
            )
            await connection.execute(
                update(tables["plugin_submissions"])
                .where(tables["plugin_submissions"].c.id == 40)
                .values(current_snapshot_id=50, current_review_case_id=60)
            )
    finally:
        await engine.dispose()


@pytest.mark.skipif(
    not POSTGRES_TEST_DATABASE_URL,
    reason="POSTGRES_TEST_DATABASE_URL is not configured",
)
def test_sqlite_data_migration_preserves_cycles_digests_and_sequences(tmp_path):
    parsed_target = make_url(POSTGRES_TEST_DATABASE_URL or "")
    assert (parsed_target.database or "").endswith("_test")
    source_path = tmp_path / "source.db"
    source_url = f"sqlite+aiosqlite:///{source_path}"

    asyncio.run(_reset_postgresql_schema(POSTGRES_TEST_DATABASE_URL or ""))
    _run_migrations(source_url)
    _run_migrations(POSTGRES_TEST_DATABASE_URL or "")
    asyncio.run(_seed_source(source_url))

    report = asyncio.run(
        migrate_sqlite_to_postgresql(
            source_database_url=source_url,
            target_database_url=POSTGRES_TEST_DATABASE_URL or "",
            expected_target_database=parsed_target.database or "",
            writers_stopped=True,
            batch_size=1,
        )
    )

    assert report.total_rows == 10
    assert report.claim == "copied"
    assert all(table.matches for table in report.tables)

    repeated_report = asyncio.run(
        migrate_sqlite_to_postgresql(
            source_database_url=source_url,
            target_database_url=POSTGRES_TEST_DATABASE_URL or "",
            expected_target_database=parsed_target.database or "",
            writers_stopped=True,
        )
    )
    assert repeated_report.claim == "reused"
    assert repeated_report.total_rows == 10

    async def set_target_setting(*, value: str) -> None:
        engine = create_async_engine(POSTGRES_TEST_DATABASE_URL or "")
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    update(Base.metadata.tables["system_settings"])
                    .where(Base.metadata.tables["system_settings"].c.id == 2)
                    .values(value=value)
                )
        finally:
            await engine.dispose()

    asyncio.run(set_target_setting(value="tampered"))
    with pytest.raises(RuntimeError, match="non-empty target does not match source"):
        asyncio.run(
            migrate_sqlite_to_postgresql(
                source_database_url=source_url,
                target_database_url=POSTGRES_TEST_DATABASE_URL or "",
                expected_target_database=parsed_target.database or "",
                writers_stopped=True,
            )
        )
    asyncio.run(set_target_setting(value="value"))

    async def verify_target() -> tuple[int, int, int, int]:
        engine = create_async_engine(POSTGRES_TEST_DATABASE_URL or "")
        tables = Base.metadata.tables
        try:
            async with engine.begin() as connection:
                submission = (
                    await connection.execute(
                        select(
                            tables["plugin_submissions"].c.current_snapshot_id,
                            tables["plugin_submissions"].c.current_review_case_id,
                        ).where(tables["plugin_submissions"].c.id == 40)
                    )
                ).one()
                parent_id = await connection.scalar(
                    select(tables["permission_groups"].c.parent_id).where(
                        tables["permission_groups"].c.id == 21
                    )
                )
                new_zone_id = await connection.scalar(
                    insert(tables["zones"])
                    .values(name="陪玩区", slug="companion", sort_order=2)
                    .returning(tables["zones"].c.id)
                )
                return submission[0], submission[1], parent_id, new_zone_id
        finally:
            await engine.dispose()

    assert asyncio.run(verify_target()) == (50, 60, 20, 6)


@pytest.mark.skipif(
    not POSTGRES_TEST_DATABASE_URL,
    reason="POSTGRES_TEST_DATABASE_URL is not configured",
)
def test_failed_migration_rolls_back_all_target_rows(tmp_path):
    parsed_target = make_url(POSTGRES_TEST_DATABASE_URL or "")
    assert (parsed_target.database or "").endswith("_test")
    source_path = tmp_path / "invalid-source.db"
    source_url = f"sqlite+aiosqlite:///{source_path}"

    asyncio.run(_reset_postgresql_schema(POSTGRES_TEST_DATABASE_URL or ""))
    _run_migrations(source_url)
    _run_migrations(POSTGRES_TEST_DATABASE_URL or "")
    asyncio.run(_seed_source(source_url, invalid_setting=True))

    with pytest.raises(Exception, match="value too long"):
        asyncio.run(
            migrate_sqlite_to_postgresql(
                source_database_url=source_url,
                target_database_url=POSTGRES_TEST_DATABASE_URL or "",
                expected_target_database=parsed_target.database or "",
                writers_stopped=True,
            )
        )

    async def target_rows() -> int:
        engine = create_async_engine(POSTGRES_TEST_DATABASE_URL or "")
        try:
            async with engine.connect() as connection:
                total = 0
                for table in Base.metadata.sorted_tables:
                    total += int(
                        await connection.scalar(
                            select(func.count()).select_from(table)
                        )
                    )
                return total
        finally:
            await engine.dispose()

    assert asyncio.run(target_rows()) == 0
