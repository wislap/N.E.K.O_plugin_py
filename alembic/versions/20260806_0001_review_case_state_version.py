"""serialize review case mutations with terminal decisions

Revision ID: 20260806_0001
Revises: 20260805_0001
Create Date: 2026-08-06
"""

from alembic import op
import sqlalchemy as sa


revision = "20260806_0001"
down_revision = "20260805_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("plugin_review_cases") as batch_op:
        batch_op.add_column(
            sa.Column(
                "state_version",
                sa.Integer(),
                nullable=False,
                server_default="1",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("plugin_review_cases") as batch_op:
        batch_op.drop_column("state_version")
