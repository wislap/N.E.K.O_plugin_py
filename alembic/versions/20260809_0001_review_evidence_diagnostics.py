"""persist actionable diagnostics with immutable review evidence

Revision ID: 20260809_0001
Revises: 20260806_0001
"""

import sqlalchemy as sa

from alembic import op

revision = "20260809_0001"
down_revision = "20260806_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("plugin_review_evidence_runs") as batch_op:
        batch_op.add_column(sa.Column("diagnostic_code", sa.String(80), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("plugin_review_evidence_runs") as batch_op:
        batch_op.drop_column("diagnostic_code")
