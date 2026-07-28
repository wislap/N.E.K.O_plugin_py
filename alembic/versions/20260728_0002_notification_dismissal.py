"""add durable notification dismissal and dedupe

Revision ID: 20260728_0002
Revises: 20260728_0001
Create Date: 2026-07-28
"""

from alembic import op
import sqlalchemy as sa


revision = "20260728_0002"
down_revision = "20260728_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "notifications",
        sa.Column("dedupe_key", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "notifications",
        sa.Column("dismissed_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_notifications_dismissed_at",
        "notifications",
        ["dismissed_at"],
    )
    op.create_index(
        "uq_notifications_user_dedupe_key",
        "notifications",
        ["user_id", "dedupe_key"],
        unique=True,
        sqlite_where=sa.text("dedupe_key IS NOT NULL"),
        postgresql_where=sa.text("dedupe_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_notifications_user_dedupe_key",
        table_name="notifications",
    )
    op.drop_index(
        "ix_notifications_dismissed_at",
        table_name="notifications",
    )
    op.drop_column("notifications", "dismissed_at")
    op.drop_column("notifications", "dedupe_key")
