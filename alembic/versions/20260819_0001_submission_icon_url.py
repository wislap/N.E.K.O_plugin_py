"""store optional plugin icons in submission snapshots

Revision ID: 20260819_0001
Revises: 20260816_0001
"""

from alembic import op
import sqlalchemy as sa


revision = "20260819_0001"
down_revision = "20260816_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "plugin_submission_snapshots",
        sa.Column("icon_url", sa.String(length=500), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("plugin_submission_snapshots", "icon_url")
