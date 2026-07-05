"""add Auth User projection

Revision ID: 20260705_0001
Revises: 20260611_0001
Create Date: 2026-07-05
"""
from alembic import op
import sqlalchemy as sa


revision = "20260705_0001"
down_revision = "20260611_0001"
branch_labels = None
depends_on = None


def _has_column(table_name: str, column_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return column_name in {
        column["name"] for column in inspector.get_columns(table_name)
    }


def _has_index(table_name: str, index_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return index_name in {
        index["name"] for index in inspector.get_indexes(table_name)
    }


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        if not _has_column("users", "auth_user_id"):
            batch_op.add_column(sa.Column("auth_user_id", sa.String(length=255), nullable=True))

    if not _has_index("users", "ix_users_auth_user_id"):
        op.create_index("ix_users_auth_user_id", "users", ["auth_user_id"], unique=True)


def downgrade() -> None:
    if _has_index("users", "ix_users_auth_user_id"):
        op.drop_index("ix_users_auth_user_id", table_name="users")

    with op.batch_alter_table("users") as batch_op:
        if _has_column("users", "auth_user_id"):
            batch_op.drop_column("auth_user_id")
