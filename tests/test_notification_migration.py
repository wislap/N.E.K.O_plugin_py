import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_notification_dismissal_migration_preserves_existing_audit_rows(
    tmp_path: Path,
):
    repository = Path(__file__).resolve().parents[1]
    database = tmp_path / "notification-dismissal.db"
    environment = {
        **os.environ,
        "ENVIRONMENT": "development",
        "SECRET_KEY": "test-only-notification-migration-secret",
        "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
    }
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "20260728_0001"],
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    with sqlite3.connect(database) as connection:
        connection.execute("pragma foreign_keys = off")
        connection.execute(
            """
            insert into notifications (
                id, user_id, type, title, content, target_url,
                is_read, created_at, read_at
            ) values (
                101, 999, 'review', 'legacy', null, null,
                0, '2026-07-28 00:00:00', null
            )
            """
        )
        connection.commit()

    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    with sqlite3.connect(database) as connection:
        columns = {
            row[1] for row in connection.execute("pragma table_info(notifications)")
        }
        indexes = {
            row[1] for row in connection.execute("pragma index_list(notifications)")
        }
        legacy = connection.execute(
            "select title, dedupe_key, dismissed_at from notifications where id = 101"
        ).fetchone()
    assert {"dedupe_key", "dismissed_at"} <= columns
    assert {
        "ix_notifications_dismissed_at",
        "uq_notifications_user_dedupe_key",
    } <= indexes
    assert legacy == ("legacy", None, None)

    subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "20260728_0001"],
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    with sqlite3.connect(database) as connection:
        columns = {
            row[1] for row in connection.execute("pragma table_info(notifications)")
        }
        legacy_title = connection.execute(
            "select title from notifications where id = 101"
        ).fetchone()
    assert "dedupe_key" not in columns
    assert "dismissed_at" not in columns
    assert legacy_title == ("legacy",)
