"""add plugin daily stats aggregation table

Revision ID: 20260823_0001
Revises: 20260822_0001
"""

import sqlalchemy as sa

from alembic import op


revision = "20260823_0001"
down_revision = "20260822_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Create plugin_daily_stats table
    op.create_table(
        "plugin_daily_stats",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("plugin_id", sa.Integer(), nullable=False),
        sa.Column("stat_date", sa.Date(), nullable=False),
        sa.Column("view_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("download_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("comment_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("issue_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["plugin_id"], ["plugins.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "plugin_id", "stat_date", name="uq_plugin_daily_stats_plugin_date"
        ),
    )
    
    # Create composite index for trend queries
    op.create_index(
        "ix_plugin_daily_stats_plugin_date",
        "plugin_daily_stats",
        ["plugin_id", "stat_date"],
    )


def downgrade() -> None:
    op.drop_index("ix_plugin_daily_stats_plugin_date", "plugin_daily_stats")
    op.drop_table("plugin_daily_stats")
