"""add plugin analytics tables and counters

Revision ID: 20260822_0001
Revises: 20260819_0001
"""

import sqlalchemy as sa

from alembic import op


revision = "20260822_0001"
down_revision = "20260819_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Create plugin_view_logs table
    op.create_table(
        "plugin_view_logs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("plugin_id", sa.Integer(), nullable=False),
        sa.Column("viewed_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["plugin_id"], ["plugins.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_plugin_view_logs_plugin_id", "plugin_view_logs", ["plugin_id"])
    op.create_index("ix_plugin_view_logs_viewed_at", "plugin_view_logs", ["viewed_at"])
    op.create_index(
        "ix_plugin_view_logs_plugin_viewed",
        "plugin_view_logs",
        ["plugin_id", "viewed_at"],
    )

    # Add counter columns to plugins table
    op.add_column("plugins", sa.Column("view_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("plugins", sa.Column("comment_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("plugins", sa.Column("issue_count", sa.Integer(), nullable=False, server_default="0"))

    # Create composite index for author queries
    op.create_index("idx_plugins_author_status", "plugins", ["author_id", "status"])

    # Backfill comment_count from existing data
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("""
            UPDATE plugins p
            SET comment_count = COALESCE((
                SELECT COUNT(*)
                FROM conversation_messages cm
                JOIN plugin_comment_threads pct ON cm.conversation_id = pct.conversation_id
                WHERE pct.plugin_id = p.id
            ), 0)
        """))
        
        # Backfill issue_count from existing data
        bind.execute(sa.text("""
            UPDATE plugins p
            SET issue_count = COALESCE((
                SELECT COUNT(*)
                FROM plugin_issues pi
                WHERE pi.plugin_id = p.id
            ), 0)
        """))


def downgrade() -> None:
    op.drop_index("idx_plugins_author_status", "plugins")
    op.drop_column("plugins", "issue_count")
    op.drop_column("plugins", "comment_count")
    op.drop_column("plugins", "view_count")
    
    op.drop_index("ix_plugin_view_logs_plugin_viewed", "plugin_view_logs")
    op.drop_index("ix_plugin_view_logs_viewed_at", "plugin_view_logs")
    op.drop_index("ix_plugin_view_logs_plugin_id", "plugin_view_logs")
    op.drop_table("plugin_view_logs")
