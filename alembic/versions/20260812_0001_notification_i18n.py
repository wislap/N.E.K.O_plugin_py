"""store localizable notification message references

Revision ID: 20260812_0001
Revises: 20260810_0001
"""

import sqlalchemy as sa

from alembic import op

revision = "20260812_0001"
down_revision = "20260810_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("title_key", sa.String(160), nullable=True))
    op.add_column("notifications", sa.Column("title_params", sa.JSON(), nullable=True))
    op.add_column("notifications", sa.Column("content_key", sa.String(160), nullable=True))
    op.add_column("notifications", sa.Column("content_params", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("notifications", "content_params")
    op.drop_column("notifications", "content_key")
    op.drop_column("notifications", "title_params")
    op.drop_column("notifications", "title_key")
