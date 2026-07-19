import importlib.util
from io import StringIO
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from alembic.migration import MigrationContext
from alembic.operations import Operations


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
        "plugin_review_jobs",
        "plugin_review_evidence_waivers",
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
    assert "plugin_review_jobs" not in tables
    assert "plugin_review_evidence_waivers" not in tables


def test_review_evidence_postgresql_downgrade_removes_owned_enum_types():
    repository = Path(__file__).resolve().parents[1]
    migration_path = (
        repository
        / "alembic"
        / "versions"
        / "20260719_0001_review_evidence_foundation.py"
    )
    spec = importlib.util.spec_from_file_location(
        "review_evidence_foundation_migration",
        migration_path,
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    output = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": output},
    )
    migration.op = Operations(context)

    migration.downgrade()

    statements = output.getvalue()
    assert "DROP TYPE reviewevidencestatus" in statements
    assert "DROP TYPE reviewevidencesource" in statements


def test_review_job_postgresql_downgrade_removes_owned_enum_type():
    repository = Path(__file__).resolve().parents[1]
    migration_path = (
        repository
        / "alembic"
        / "versions"
        / "20260719_0002_review_job_orchestration.py"
    )
    spec = importlib.util.spec_from_file_location(
        "review_job_orchestration_migration",
        migration_path,
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    output = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": output},
    )
    migration.op = Operations(context)

    migration.downgrade()

    assert "DROP TYPE reviewjobstatus" in output.getvalue()
