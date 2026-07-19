"""bind review jobs and evidence to stable check ids

Revision ID: 20260719_0004
Revises: 20260719_0003
Create Date: 2026-07-19
"""

from alembic import op
import sqlalchemy as sa


revision = "20260719_0004"
down_revision = "20260719_0003"
branch_labels = None
depends_on = None


RUFF_CHECK_ID = "python.ruff"


def upgrade() -> None:
    op.add_column(
        "plugin_review_jobs",
        sa.Column(
            "check_id",
            sa.String(length=120),
            nullable=False,
            server_default=RUFF_CHECK_ID,
        ),
    )
    op.create_index(
        "ix_plugin_review_jobs_check_id",
        "plugin_review_jobs",
        ["check_id"],
    )
    op.drop_index(
        "uq_plugin_review_jobs_active_snapshot",
        table_name="plugin_review_jobs",
    )
    op.create_index(
        "uq_plugin_review_jobs_active_snapshot_check",
        "plugin_review_jobs",
        ["snapshot_id", "check_id"],
        unique=True,
        sqlite_where=sa.text("status IN ('QUEUED', 'RUNNING')"),
        postgresql_where=sa.text("status IN ('QUEUED', 'RUNNING')"),
    )

    op.add_column(
        "plugin_review_evidence_runs",
        sa.Column(
            "check_id",
            sa.String(length=120),
            nullable=False,
            server_default=RUFF_CHECK_ID,
        ),
    )
    op.create_index(
        "ix_plugin_review_evidence_runs_check_id",
        "plugin_review_evidence_runs",
        ["check_id"],
    )


def downgrade() -> None:
    connection = op.get_bind()
    duplicate_snapshot = connection.execute(
        sa.text(
            """
            SELECT snapshot_id
            FROM plugin_review_jobs
            WHERE status IN ('QUEUED', 'RUNNING')
            GROUP BY snapshot_id
            HAVING COUNT(*) > 1
            LIMIT 1
            """
        )
    ).first()
    if duplicate_snapshot is not None:
        raise RuntimeError(
            "cannot downgrade review check matrix while a snapshot has "
            "multiple active check jobs; finish or cancel those jobs first"
        )

    op.drop_index(
        "ix_plugin_review_evidence_runs_check_id",
        table_name="plugin_review_evidence_runs",
    )
    op.drop_column("plugin_review_evidence_runs", "check_id")

    op.drop_index(
        "uq_plugin_review_jobs_active_snapshot_check",
        table_name="plugin_review_jobs",
    )
    op.create_index(
        "uq_plugin_review_jobs_active_snapshot",
        "plugin_review_jobs",
        ["snapshot_id"],
        unique=True,
        sqlite_where=sa.text("status IN ('QUEUED', 'RUNNING')"),
        postgresql_where=sa.text("status IN ('QUEUED', 'RUNNING')"),
    )
    op.drop_index(
        "ix_plugin_review_jobs_check_id",
        table_name="plugin_review_jobs",
    )
    op.drop_column("plugin_review_jobs", "check_id")
