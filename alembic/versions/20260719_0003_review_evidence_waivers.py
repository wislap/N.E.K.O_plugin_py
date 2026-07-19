"""add audited waivers for failed deterministic review evidence

Revision ID: 20260719_0003
Revises: 20260719_0002
Create Date: 2026-07-19
"""

from alembic import op
import sqlalchemy as sa


revision = "20260719_0003"
down_revision = "20260719_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plugin_review_evidence_waivers",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("evidence_run_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_by", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["evidence_run_id"],
            ["plugin_review_evidence_runs.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("id", "evidence_run_id", "actor_id"):
        op.create_index(
            f"ix_plugin_review_evidence_waivers_{column}",
            "plugin_review_evidence_waivers",
            [column],
        )
    op.create_index(
        "uq_review_evidence_waivers_active_run",
        "plugin_review_evidence_waivers",
        ["evidence_run_id"],
        unique=True,
        sqlite_where=sa.text("revoked_at IS NULL"),
        postgresql_where=sa.text("revoked_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_review_evidence_waivers_active_run",
        table_name="plugin_review_evidence_waivers",
    )
    for column in ("actor_id", "evidence_run_id", "id"):
        op.drop_index(
            f"ix_plugin_review_evidence_waivers_{column}",
            table_name="plugin_review_evidence_waivers",
        )
    op.drop_table("plugin_review_evidence_waivers")
