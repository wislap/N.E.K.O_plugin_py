"""add user soft delete marker

Revision ID: 20260609_0001
Revises: 20260607_0001
Create Date: 2026-06-09
"""
from alembic import op
import sqlalchemy as sa


revision = "20260609_0001"
down_revision = "20260607_0001"
branch_labels = None
depends_on = None


def _has_column(table_name: str, column_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return column_name in {
        column["name"] for column in inspector.get_columns(table_name)
    }


def upgrade() -> None:
    if not _has_column("users", "deleted_at"):
        with op.batch_alter_table("users") as batch_op:
            batch_op.add_column(sa.Column("deleted_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    if _has_column("users", "deleted_at"):
        with op.batch_alter_table("users") as batch_op:
            batch_op.drop_column("deleted_at")
