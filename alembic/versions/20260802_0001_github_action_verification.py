"""use GitHub Actions as the default plugin verification provider

Revision ID: 20260802_0001
Revises: 20260728_0002
"""

import sqlalchemy as sa

from alembic import op

revision = "20260802_0001"
down_revision = "20260728_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Historical python.ruff rows remain historical evidence. Only defaults for
    # newly created jobs and evidence switch to the provider-neutral check id.
    with op.batch_alter_table("plugin_review_jobs") as batch_op:
        batch_op.alter_column(
            "check_id",
            existing_type=sa.String(length=120),
            existing_nullable=False,
            server_default="plugin.verify",
        )
    with op.batch_alter_table("plugin_review_evidence_runs") as batch_op:
        batch_op.alter_column(
            "check_id",
            existing_type=sa.String(length=120),
            existing_nullable=False,
            server_default="plugin.verify",
        )


def downgrade() -> None:
    with op.batch_alter_table("plugin_review_jobs") as batch_op:
        batch_op.alter_column(
            "check_id",
            existing_type=sa.String(length=120),
            existing_nullable=False,
            server_default="python.ruff",
        )
    with op.batch_alter_table("plugin_review_evidence_runs") as batch_op:
        batch_op.alter_column(
            "check_id",
            existing_type=sa.String(length=120),
            existing_nullable=False,
            server_default="python.ruff",
        )
