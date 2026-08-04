"""Prevent duplicate revision numbers for one submission.

Revision ID: 20260804_0002
Revises: 20260804_0001
"""

from alembic import op


revision = "20260804_0002"
down_revision = "20260804_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("plugin_submission_snapshots") as batch_op:
        batch_op.create_unique_constraint(
            "uq_submission_snapshot_revision",
            ["submission_id", "revision_number"],
        )


def downgrade() -> None:
    with op.batch_alter_table("plugin_submission_snapshots") as batch_op:
        batch_op.drop_constraint(
            "uq_submission_snapshot_revision",
            type_="unique",
        )
