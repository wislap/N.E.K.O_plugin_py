import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_review_evidence_migration_upgrades_and_downgrades(tmp_path: Path):
    repository = Path(__file__).resolve().parents[1]
    database = tmp_path / "review-evidence.db"
    environment = {
        **os.environ,
        "ENVIRONMENT": "development",
        "SECRET_KEY": "test-only-review-evidence-migration-secret-000000",
        "DATABASE_URL": f"sqlite+aiosqlite:///{database}",
    }

    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    with sqlite3.connect(database) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "select name from sqlite_master where type='table'"
            )
        }
    assert {
        "plugin_review_evidence_runs",
        "plugin_review_evidence_findings",
    } <= tables

    subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "20260705_0001"],
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    with sqlite3.connect(database) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "select name from sqlite_master where type='table'"
            )
        }
    assert "plugin_review_evidence_runs" not in tables
    assert "plugin_review_evidence_findings" not in tables
