"""add stable review worker presence

Revision ID: 20260719_0005
Revises: 20260719_0004
Create Date: 2026-07-19
"""

from alembic import op
import sqlalchemy as sa


revision = "20260719_0005"
down_revision = "20260719_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plugin_review_workers",
        sa.Column("worker_id", sa.String(length=120), nullable=False),
        sa.Column("incarnation_id", sa.String(length=64), nullable=False),
        sa.Column("current_job_id", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("stopped_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["current_job_id"],
            ["plugin_review_jobs.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("worker_id"),
        sa.UniqueConstraint("incarnation_id"),
    )
    op.create_index(
        "ix_plugin_review_workers_current_job_id",
        "plugin_review_workers",
        ["current_job_id"],
    )
    op.create_index(
        "ix_plugin_review_workers_last_seen_at",
        "plugin_review_workers",
        ["last_seen_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_plugin_review_workers_last_seen_at",
        table_name="plugin_review_workers",
    )
    op.drop_index(
        "ix_plugin_review_workers_current_job_id",
        table_name="plugin_review_workers",
    )
    op.drop_table("plugin_review_workers")
