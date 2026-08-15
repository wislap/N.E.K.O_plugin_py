from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import asyncio
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine


PREVIOUS_HEAD = "20260815_0001"
POSTGRES_TEST_DATABASE_URL = os.environ.get("POSTGRES_TEST_DATABASE_URL")


def _alembic(database: Path, revision: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", revision],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
            "ENVIRONMENT": "development",
            "DEV_AUTO_CREATE_TABLES": "false",
        },
    )


def test_legacy_plugin_reviews_are_preserved_as_shared_comment_messages(
    tmp_path: Path,
):
    database = tmp_path / "legacy-comments.db"
    previous = _alembic(database, PREVIOUS_HEAD)
    assert previous.returncode == 0, previous.stdout + previous.stderr

    with sqlite3.connect(database) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            """
            INSERT INTO users (
                id, username, email, is_active, must_change_password,
                created_at, updated_at
            ) VALUES (10, 'legacy-commenter', 'legacy@example.com', 1, 0,
                      '2026-08-15 10:00:00', '2026-08-15 10:00:00')
            """
        )
        connection.execute(
            """
            INSERT INTO plugins (
                id, name, slug, author_id, author_name, tags,
                download_count, likes, rating_average, rating_count,
                status, is_featured, created_at, updated_at
            ) VALUES (20, 'Legacy Plugin', 'legacy-plugin', 10, 'legacy-commenter',
                      '[]', 0, 0, 0, 0, 'APPROVED', 0,
                      '2026-08-15 10:00:00', '2026-08-15 10:00:00')
            """
        )
        connection.execute(
            """
            INSERT INTO reviews (
                id, plugin_id, author_id, title, content, created_at, updated_at
            ) VALUES (30, 20, 10, '使用体验', '安装很顺利。',
                      '2026-08-15 11:00:00', '2026-08-15 11:30:00')
            """
        )

    upgraded = _alembic(database, "head")
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr

    with sqlite3.connect(database) as connection:
        row = connection.execute(
            """
            SELECT c.kind, c.message_count, m.body, m.author_id,
                   m.created_at, mapping.review_id
            FROM plugin_comment_threads AS thread
            JOIN conversations AS c ON c.id = thread.conversation_id
            JOIN conversation_messages AS m ON m.conversation_id = c.id
            JOIN plugin_comment_legacy_reviews AS mapping ON mapping.message_id = m.id
            WHERE thread.plugin_id = 20
            """
        ).fetchone()

    assert row == (
        "PLUGIN_COMMENTS",
        1,
        "使用体验\n\n安装很顺利。",
        10,
        "2026-08-15 11:00:00",
        30,
    )


@pytest.mark.skipif(
    not POSTGRES_TEST_DATABASE_URL,
    reason="POSTGRES_TEST_DATABASE_URL is not configured",
)
def test_postgresql_upgrade_preserves_legacy_reviews_as_shared_comments():
    database_url = POSTGRES_TEST_DATABASE_URL or ""
    parsed_url = make_url(database_url)
    assert (parsed_url.database or "").endswith("_test")

    async def reset_and_seed_previous_head() -> None:
        engine = create_async_engine(database_url)
        try:
            async with engine.begin() as connection:
                await connection.execute(text("DROP SCHEMA public CASCADE"))
                await connection.execute(text("CREATE SCHEMA public"))
        finally:
            await engine.dispose()

        environment = {
            **os.environ,
            "DATABASE_URL": database_url,
            "ENVIRONMENT": "development",
            "DEV_AUTO_CREATE_TABLES": "false",
        }
        previous = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", PREVIOUS_HEAD],
            capture_output=True,
            text=True,
            env=environment,
        )
        assert previous.returncode == 0, previous.stdout + previous.stderr

        engine = create_async_engine(database_url)
        try:
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        """
                        INSERT INTO users (
                            id, username, email, is_active, must_change_password,
                            created_at, updated_at
                        ) VALUES (
                            10, 'legacy-pg-commenter', 'legacy-pg@example.com',
                            true, false,
                            TIMESTAMP '2026-08-15 10:00:00',
                            TIMESTAMP '2026-08-15 10:00:00'
                        )
                        """
                    )
                )
                await connection.execute(
                    text(
                        """
                        INSERT INTO plugins (
                            id, name, slug, author_id, author_name, tags,
                            download_count, likes, rating_average, rating_count,
                            status, is_featured, created_at, updated_at
                        ) VALUES (
                            20, 'Legacy PG Plugin', 'legacy-pg-plugin', 10,
                            'legacy-pg-commenter', CAST('[]' AS json), 0, 0, 0, 0,
                            'APPROVED', 0,
                            TIMESTAMP '2026-08-15 10:00:00',
                            TIMESTAMP '2026-08-15 10:00:00'
                        )
                        """
                    )
                )
                await connection.execute(
                    text(
                        """
                        INSERT INTO reviews (
                            id, plugin_id, author_id, title, content,
                            created_at, updated_at
                        ) VALUES (
                            30, 20, 10, 'PG 使用体验', '升级后仍可见。',
                            TIMESTAMP '2026-08-15 11:00:00',
                            TIMESTAMP '2026-08-15 11:30:00'
                        )
                        """
                    )
                )
        finally:
            await engine.dispose()

        upgraded = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            capture_output=True,
            text=True,
            env=environment,
        )
        assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr

    asyncio.run(reset_and_seed_previous_head())

    async def migrated_row():
        engine = create_async_engine(database_url)
        try:
            async with engine.connect() as connection:
                return (
                    await connection.execute(
                        text(
                            """
                            SELECT c.kind, c.message_count, m.body, m.author_id,
                                   mapping.review_id
                            FROM plugin_comment_threads AS thread
                            JOIN conversations AS c ON c.id = thread.conversation_id
                            JOIN conversation_messages AS m
                              ON m.conversation_id = c.id
                            JOIN plugin_comment_legacy_reviews AS mapping
                              ON mapping.message_id = m.id
                            WHERE thread.plugin_id = 20
                            """
                        )
                    )
                ).one()
        finally:
            await engine.dispose()

    assert tuple(asyncio.run(migrated_row())) == (
        "PLUGIN_COMMENTS",
        1,
        "PG 使用体验\n\n升级后仍可见。",
        10,
        30,
    )
