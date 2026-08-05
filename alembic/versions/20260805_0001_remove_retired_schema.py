"""remove retired Market-owned schema

Revision ID: 20260805_0001
Revises: 20260804_0002
Create Date: 2026-08-05

The legacy AI sandbox runtime and the Market-local administrator projection
were removed from the application before this migration. Back up the database
before upgrading: downgrade can recreate their schema, but cannot restore rows
removed from ai_sandbox_logs.
"""

from alembic import op
import sqlalchemy as sa


revision = "20260805_0001"
down_revision = "20260804_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("ai_sandbox_logs")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("is_admin")


def downgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("is_admin", sa.Boolean(), nullable=True))

    op.create_table(
        "ai_sandbox_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("plugin_id", sa.Integer(), nullable=False),
        sa.Column("task_type", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("execution_time", sa.Float(), nullable=True),
        sa.Column("input_hash", sa.String(length=64), nullable=True),
        sa.Column("output_hash", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("memory_usage", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_ai_sandbox_logs_id"),
        "ai_sandbox_logs",
        ["id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ai_sandbox_logs_plugin_id"),
        "ai_sandbox_logs",
        ["plugin_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ai_sandbox_logs_task_id"),
        "ai_sandbox_logs",
        ["task_id"],
        unique=True,
    )
