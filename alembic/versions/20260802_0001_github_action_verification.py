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

    # The new worker intentionally has no local Ruff runner. Retire only active
    # legacy jobs so it cannot claim them and report an opaque unsupported-runner
    # error; completed Ruff evidence remains unchanged as historical data.
    op.execute(
        sa.text(
            """
            UPDATE plugin_review_jobs
            SET status = 'FAILED',
                lease_token = NULL,
                lease_owner = NULL,
                lease_expires_at = NULL,
                next_attempt_at = NULL,
                failure_message = 'superseded by GitHub Actions plugin verification',
                completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP),
                updated_at = CURRENT_TIMESTAMP
            WHERE check_id = 'python.ruff'
              AND status IN ('QUEUED', 'RUNNING')
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE plugin_review_jobs
            SET status = 'QUEUED',
                failure_message = NULL,
                completed_at = NULL,
                next_attempt_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE check_id = 'python.ruff'
              AND status = 'FAILED'
              AND failure_message = 'superseded by GitHub Actions plugin verification'
            """
        )
    )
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
