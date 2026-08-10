"""add focused indexes for review job claiming

Revision ID: 20260810_0001
Revises: 20260809_0001
"""

import sqlalchemy as sa

from alembic import op

revision = "20260810_0001"
down_revision = "20260809_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_plugin_review_jobs_claimable_queued",
        "plugin_review_jobs",
        ["created_at", "id"],
        sqlite_where=sa.text("status = 'QUEUED'"),
        postgresql_where=sa.text("status = 'QUEUED'"),
    )
    op.create_index(
        "ix_plugin_review_jobs_reclaimable_running",
        "plugin_review_jobs",
        ["lease_expires_at", "created_at", "id"],
        sqlite_where=sa.text("status = 'RUNNING'"),
        postgresql_where=sa.text("status = 'RUNNING'"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_plugin_review_jobs_reclaimable_running",
        table_name="plugin_review_jobs",
    )
    op.drop_index(
        "ix_plugin_review_jobs_claimable_queued",
        table_name="plugin_review_jobs",
    )
