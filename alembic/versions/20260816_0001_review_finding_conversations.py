"""add per-finding review conversations

Revision ID: 20260816_0001
Revises: 20260815_0002
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260816_0001"
down_revision = "20260815_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute(
                "ALTER TYPE conversationkind ADD VALUE IF NOT EXISTS 'REVIEW_FINDING'"
            )
    # SQLite stores the Enum *name* in a VARCHAR sized to the longest member.
    # 20260815_0002 widened conversations.kind to VARCHAR(17) for
    # SUBMISSION_REVIEW; REVIEW_FINDING is 14 characters, so no resize is needed.

    op.create_table(
        "review_finding_conversations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("comment_id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["comment_id"], ["plugin_review_comments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("conversation_id"),
    )
    op.create_index(
        "ix_review_finding_conversations_comment_id",
        "review_finding_conversations",
        ["comment_id"],
        unique=True,
    )


def downgrade() -> None:
    # PostgreSQL enum values are not removed: there is no safe DROP VALUE.
    op.drop_index(
        "ix_review_finding_conversations_comment_id",
        table_name="review_finding_conversations",
    )
    op.drop_table("review_finding_conversations")
