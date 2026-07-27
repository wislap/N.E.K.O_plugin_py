"""add bounded review job retry schedule

Revision ID: 20260728_0001
Revises: 20260719_0005
Create Date: 2026-07-28
"""

from alembic import op
import sqlalchemy as sa


revision = "20260728_0001"
down_revision = "20260719_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "plugin_review_jobs",
        sa.Column("next_attempt_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_plugin_review_jobs_next_attempt_at",
        "plugin_review_jobs",
        ["next_attempt_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_plugin_review_jobs_next_attempt_at",
        table_name="plugin_review_jobs",
    )
    op.drop_column("plugin_review_jobs", "next_attempt_at")
