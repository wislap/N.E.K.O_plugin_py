"""add safe provider diagnostics to review jobs

Revision ID: 20260802_0002
Revises: 20260802_0001
"""

import sqlalchemy as sa

from alembic import op

revision = "20260802_0002"
down_revision = "20260802_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("plugin_review_jobs") as batch_op:
        batch_op.add_column(sa.Column("diagnostic_code", sa.String(length=80)))
        batch_op.add_column(sa.Column("details_url", sa.String(length=500)))


def downgrade() -> None:
    with op.batch_alter_table("plugin_review_jobs") as batch_op:
        batch_op.drop_column("details_url")
        batch_op.drop_column("diagnostic_code")
