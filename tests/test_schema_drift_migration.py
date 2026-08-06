from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys


REPOSITORY = Path(__file__).resolve().parents[1]
PREVIOUS_HEAD = "20260804_0002"
REVIEW_CASE_VERSION_PREVIOUS_HEAD = "20260805_0001"


def alembic_environment(database: Path) -> dict[str, str]:
    return {
        **os.environ,
        "ENVIRONMENT": "development",
        "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
    }


def run_alembic(database: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=REPOSITORY,
        env=alembic_environment(database),
        check=False,
        capture_output=True,
        text=True,
    )


def table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "select name from sqlite_master where type = 'table'"
        )
    }


def column_names(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"pragma table_info({table})")}


def test_legacy_schema_cleanup_removes_retired_objects_without_losing_users(
    tmp_path: Path,
):
    database = tmp_path / "legacy-schema-cleanup.db"
    upgraded_to_previous_head = run_alembic(database, "upgrade", PREVIOUS_HEAD)
    assert upgraded_to_previous_head.returncode == 0, upgraded_to_previous_head.stderr

    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            insert into users (
                id, username, email, is_active, is_admin, must_change_password
            ) values (101, 'legacy_admin', 'legacy-admin@example.com', 1, 1, 0)
            """
        )
        connection.execute(
            """
            insert into ai_sandbox_logs (
                id, task_id, plugin_id, task_type, status, created_at
            ) values (
                202, 'retired-task', 303, 'review', 'completed',
                '2026-07-01 12:00:00'
            )
            """
        )
        connection.commit()

    upgraded_to_head = run_alembic(database, "upgrade", "head")
    assert upgraded_to_head.returncode == 0, upgraded_to_head.stderr

    with sqlite3.connect(database) as connection:
        tables = table_names(connection)
        user_columns = column_names(connection, "users")
        user = connection.execute(
            "select username, email, is_active from users where id = 101"
        ).fetchone()
        integrity = connection.execute("pragma integrity_check").fetchone()
        foreign_key_errors = connection.execute("pragma foreign_key_check").fetchall()

    assert "ai_sandbox_logs" not in tables
    assert "is_admin" not in user_columns
    assert user == ("legacy_admin", "legacy-admin@example.com", 1)
    assert integrity == ("ok",)
    assert foreign_key_errors == []


def test_alembic_head_matches_application_metadata(tmp_path: Path):
    database = tmp_path / "schema-drift.db"
    upgraded = run_alembic(database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr

    checked = run_alembic(database, "check")
    assert checked.returncode == 0, checked.stderr
    assert "No new upgrade operations detected" in checked.stdout

    with sqlite3.connect(database) as connection:
        assert "state_version" in column_names(connection, "plugin_review_cases")


def test_review_case_state_version_migration_round_trips(tmp_path: Path):
    database = tmp_path / "review-case-state-version.db"
    previous = run_alembic(
        database,
        "upgrade",
        REVIEW_CASE_VERSION_PREVIOUS_HEAD,
    )
    assert previous.returncode == 0, previous.stderr

    with sqlite3.connect(database) as connection:
        assert "state_version" not in column_names(
            connection,
            "plugin_review_cases",
        )

    upgraded = run_alembic(database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    with sqlite3.connect(database) as connection:
        columns = {
            row[1]: row
            for row in connection.execute("pragma table_info(plugin_review_cases)")
        }
        assert columns["state_version"][3] == 1
        assert columns["state_version"][4] == "'1'"

    downgraded = run_alembic(
        database,
        "downgrade",
        REVIEW_CASE_VERSION_PREVIOUS_HEAD,
    )
    assert downgraded.returncode == 0, downgraded.stderr
    with sqlite3.connect(database) as connection:
        assert "state_version" not in column_names(
            connection,
            "plugin_review_cases",
        )


def test_legacy_schema_cleanup_can_restore_only_the_retired_shape(tmp_path: Path):
    database = tmp_path / "legacy-schema-downgrade.db"
    upgraded = run_alembic(database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr

    downgraded = run_alembic(database, "downgrade", PREVIOUS_HEAD)
    assert downgraded.returncode == 0, downgraded.stderr

    with sqlite3.connect(database) as connection:
        tables = table_names(connection)
        user_columns = column_names(connection, "users")
        sandbox_rows = connection.execute(
            "select count(*) from ai_sandbox_logs"
        ).fetchone()

    assert "ai_sandbox_logs" in tables
    assert "is_admin" in user_columns
    assert sandbox_rows == (0,)

    reupgraded = run_alembic(database, "upgrade", "head")
    assert reupgraded.returncode == 0, reupgraded.stderr
