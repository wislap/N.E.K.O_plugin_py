"""add deterministic review job orchestration

Revision ID: 20260719_0002
Revises: 20260719_0001
Create Date: 2026-07-19
"""

from alembic import op
import sqlalchemy as sa


revision = "20260719_0002"
down_revision = "20260719_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plugin_review_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("snapshot_id", sa.Integer(), nullable=False),
        sa.Column("requested_by", sa.Integer(), nullable=False),
        sa.Column("evidence_run_id", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "QUEUED",
                "RUNNING",
                "COMPLETED",
                "FAILED",
                name="reviewjobstatus",
            ),
            nullable=False,
        ),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("lease_token", sa.String(length=64), nullable=True),
        sa.Column("lease_owner", sa.String(length=120), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=True),
        sa.Column("failure_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["plugin_submission_snapshots.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"]),
        sa.ForeignKeyConstraint(
            ["evidence_run_id"],
            ["plugin_review_evidence_runs.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("evidence_run_id"),
        sa.UniqueConstraint("lease_token"),
    )
    op.create_index(
        "ix_plugin_review_jobs_id",
        "plugin_review_jobs",
        ["id"],
    )
    op.create_index(
        "ix_plugin_review_jobs_snapshot_id",
        "plugin_review_jobs",
        ["snapshot_id"],
    )
    op.create_index(
        "ix_plugin_review_jobs_requested_by",
        "plugin_review_jobs",
        ["requested_by"],
    )
    op.create_index(
        "ix_plugin_review_jobs_status",
        "plugin_review_jobs",
        ["status"],
    )
    op.create_index(
        "ix_plugin_review_jobs_lease_expires_at",
        "plugin_review_jobs",
        ["lease_expires_at"],
    )
    op.create_index(
        "uq_plugin_review_jobs_active_snapshot",
        "plugin_review_jobs",
        ["snapshot_id"],
        unique=True,
        sqlite_where=sa.text("status IN ('QUEUED', 'RUNNING')"),
        postgresql_where=sa.text("status IN ('QUEUED', 'RUNNING')"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_plugin_review_jobs_active_snapshot",
        table_name="plugin_review_jobs",
    )
    op.drop_index(
        "ix_plugin_review_jobs_lease_expires_at",
        table_name="plugin_review_jobs",
    )
    op.drop_index("ix_plugin_review_jobs_status", table_name="plugin_review_jobs")
    op.drop_index(
        "ix_plugin_review_jobs_requested_by",
        table_name="plugin_review_jobs",
    )
    op.drop_index(
        "ix_plugin_review_jobs_snapshot_id",
        table_name="plugin_review_jobs",
    )
    op.drop_index("ix_plugin_review_jobs_id", table_name="plugin_review_jobs")
    op.drop_table("plugin_review_jobs")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        sa.Enum(name="reviewjobstatus").drop(bind, checkfirst=True)

