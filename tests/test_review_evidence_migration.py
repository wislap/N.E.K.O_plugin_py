import importlib.util
import os
import sqlite3
import subprocess
import sys
from io import StringIO
from pathlib import Path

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
        [sys.executable, "-m", "alembic", "upgrade", "20260719_0003"],
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            insert into plugin_review_evidence_runs (
                id, snapshot_id, source, provider, external_run_id, commit_sha,
                status, config_version, report_digest, details_url,
                completed_at, created_at
            ) values (
                101, 999, 'DETERMINISTIC', 'market-ruff-runner', 'legacy-run',
                ?, 'PASSED', 'legacy-policy', ?, null,
                '2026-07-19 00:00:00', '2026-07-19 00:00:00'
            )
            """,
            ("a" * 40, "b" * 64),
        )
        connection.execute(
            """
            insert into plugin_review_jobs (
                id, snapshot_id, requested_by, evidence_run_id, status,
                attempt_count, lease_token, lease_owner, lease_expires_at,
                failure_message, created_at, updated_at, started_at, completed_at
            ) values (
                102, 999, 998, 101, 'COMPLETED', 1, null, null, null, null,
                '2026-07-19 00:00:00', '2026-07-19 00:00:00',
                '2026-07-19 00:00:00', '2026-07-19 00:00:00'
            )
            """
        )
        connection.executemany(
            """
            insert into plugin_review_jobs (
                id, snapshot_id, requested_by, evidence_run_id, status,
                attempt_count, lease_token, lease_owner, lease_expires_at,
                failure_message, created_at, updated_at, started_at, completed_at
            ) values (
                ?, ?, 998, null, ?, 1, ?, ?, ?, null,
                '2026-07-19 00:00:00', '2026-07-19 00:00:00', ?, null
            )
            """,
            (
                (103, 1000, "QUEUED", None, None, None, None),
                (
                    104,
                    1001,
                    "RUNNING",
                    "legacy-lease",
                    "legacy-worker",
                    "2026-07-20 00:00:00",
                    "2026-07-19 00:00:00",
                ),
            ),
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
        connection.execute(
            """
            insert into plugin_review_jobs (
                id, snapshot_id, requested_by, evidence_run_id, check_id,
                status, attempt_count, created_at, updated_at, completed_at
            ) values (
                105, 999, 998, 101, 'python.ruff', 'COMPLETED', 1,
                '2026-08-04 00:00:00', '2026-08-04 00:00:00',
                '2026-08-04 00:00:00'
            )
            """
        )
        connection.commit()
        tables = {
            row[0]
            for row in connection.execute(
                "select name from sqlite_master where type='table'"
            )
        }
        job_columns = {
            row[1]
            for row in connection.execute("pragma table_info(plugin_review_jobs)")
        }
        evidence_columns = {
            row[1]
            for row in connection.execute(
                "pragma table_info(plugin_review_evidence_runs)"
            )
        }
        job_indexes = {
            row[1]: row[2]
            for row in connection.execute(
                "pragma index_list(plugin_review_jobs)"
            )
        }
        migrated_job_check = connection.execute(
            "select check_id from plugin_review_jobs where id = 102"
        ).fetchone()
        migrated_evidence_check = connection.execute(
            "select check_id from plugin_review_evidence_runs where id = 101"
        ).fetchone()
        reused_evidence_jobs = connection.execute(
            "select id from plugin_review_jobs where evidence_run_id = 101 order by id"
        ).fetchall()
        retired_active_jobs = connection.execute(
            """
            select id, check_id, status, lease_token, lease_owner,
                   lease_expires_at, next_attempt_at, failure_message,
                   completed_at
            from plugin_review_jobs
            where id in (103, 104)
            order by id
            """
        ).fetchall()
    assert {
        "plugin_review_evidence_runs",
        "plugin_review_evidence_findings",
        "plugin_review_jobs",
        "plugin_review_evidence_waivers",
        "plugin_review_workers",
    } <= tables
    assert "check_id" in job_columns
    assert "next_attempt_at" in job_columns
    assert "diagnostic_code" in job_columns
    assert "details_url" in job_columns
    assert "check_id" in evidence_columns
    assert "diagnostic_code" in evidence_columns
    assert job_indexes["ix_plugin_review_jobs_evidence_run_id"] == 0
    assert migrated_job_check == ("python.ruff",)
    assert migrated_evidence_check == ("python.ruff",)
    assert reused_evidence_jobs == [(102,), (105,)]
    assert [row[:-1] for row in retired_active_jobs] == [
        (
            103,
            "python.ruff",
            "FAILED",
            None,
            None,
            None,
            None,
            "superseded by GitHub Actions plugin verification",
        ),
        (
            104,
            "python.ruff",
            "FAILED",
            None,
            None,
            None,
            None,
            "superseded by GitHub Actions plugin verification",
        ),
    ]
    assert all(row[-1] is not None for row in retired_active_jobs)

    subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "20260728_0002"],
        cwd=repository,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    with sqlite3.connect(database) as connection:
        restored_jobs = connection.execute(
            """
            select id, status, failure_message, completed_at
            from plugin_review_jobs
            where id in (103, 104)
            order by id
            """
        ).fetchall()
    assert restored_jobs == [
        (103, "QUEUED", None, None),
        (104, "QUEUED", None, None),
    ]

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
    assert "plugin_review_workers" not in tables


def test_review_check_matrix_downgrade_rejects_multiple_active_checks(
    tmp_path: Path,
):
    repository = Path(__file__).resolve().parents[1]
    database = tmp_path / "review-check-matrix-downgrade.db"
    environment = {
        **os.environ,
        "ENVIRONMENT": "development",
        "SECRET_KEY": "test-only-review-check-matrix-downgrade-secret",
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
        connection.execute("pragma foreign_keys = off")
        for job_id, check_id in ((201, "python.ruff"), (202, "package.contract")):
            connection.execute(
                """
                insert into plugin_review_jobs (
                    id, snapshot_id, requested_by, check_id, status,
                    attempt_count, created_at, updated_at
                ) values (
                    ?, 999, 998, ?, 'QUEUED', 0,
                    '2026-07-19 00:00:00', '2026-07-19 00:00:00'
                )
                """,
                (job_id, check_id),
            )
        connection.commit()

    downgrade = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "20260719_0003"],
        cwd=repository,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert downgrade.returncode != 0
    assert "multiple active check jobs" in (downgrade.stdout + downgrade.stderr)
    with sqlite3.connect(database) as connection:
        columns = {
            row[1]
            for row in connection.execute("pragma table_info(plugin_review_jobs)")
        }
    assert "check_id" in columns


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
