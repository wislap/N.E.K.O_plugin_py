"""add review conversations and shared plugin comments

Revision ID: 20260815_0002
Revises: 20260815_0001
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from alembic import op
import sqlalchemy as sa


revision = "20260815_0002"
down_revision = "20260815_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute("ALTER TYPE conversationkind ADD VALUE IF NOT EXISTS 'SUBMISSION_REVIEW'")
            op.execute("ALTER TYPE conversationkind ADD VALUE IF NOT EXISTS 'PLUGIN_COMMENTS'")
    else:
        # SQLite persists Enum names in a VARCHAR sized to the longest value.
        # The original PLUGIN_ISSUE-only schema used VARCHAR(12).
        with op.batch_alter_table("conversations") as batch_op:
            batch_op.alter_column(
                "kind",
                existing_type=sa.String(length=12),
                type_=sa.String(length=17),
                existing_nullable=False,
            )

    op.create_table(
        "submission_review_conversations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("submission_id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["submission_id"], ["plugin_submissions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("conversation_id"),
    )
    op.create_index(
        "ix_submission_review_conversations_submission_id",
        "submission_review_conversations",
        ["submission_id"],
        unique=True,
    )

    op.create_table(
        "plugin_comment_threads",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("plugin_id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["plugin_id"], ["plugins.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("conversation_id"),
    )
    op.create_index(
        "ix_plugin_comment_threads_plugin_id",
        "plugin_comment_threads",
        ["plugin_id"],
        unique=True,
    )

    op.create_table(
        "plugin_comment_legacy_reviews",
        sa.Column("review_id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["review_id"], ["reviews.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["message_id"], ["conversation_messages.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("review_id"),
        sa.UniqueConstraint("message_id"),
    )

    _migrate_legacy_reviews(bind)


def _migrate_legacy_reviews(bind) -> None:
    rows = list(
        bind.execute(
            sa.text(
                "SELECT id, plugin_id, author_id, title, content, created_at, updated_at "
                "FROM reviews ORDER BY plugin_id, id"
            )
        ).mappings()
    )
    by_plugin: dict[int, list[dict]] = defaultdict(list)
    for row in rows:
        by_plugin[int(row["plugin_id"])].append(dict(row))

    for plugin_id, reviews in by_plugin.items():
        created_at = reviews[0]["created_at"] or datetime.now()
        last_message_at = (
            reviews[-1]["created_at"]
            or reviews[-1]["updated_at"]
            or created_at
        )
        conversation_id = bind.execute(
            sa.text(
                "INSERT INTO conversations "
                "(kind, message_count, last_message_at, created_at, updated_at) "
                "VALUES (:kind, :count, :last_message_at, :created_at, :updated_at) "
                "RETURNING id"
            ),
            {
                "kind": "PLUGIN_COMMENTS",
                "count": len(reviews),
                "last_message_at": last_message_at,
                "created_at": created_at,
                "updated_at": last_message_at,
            },
        ).scalar_one()
        bind.execute(
            sa.text(
                "INSERT INTO plugin_comment_threads "
                "(plugin_id, conversation_id, created_at) "
                "VALUES (:plugin_id, :conversation_id, :created_at)"
            ),
            {
                "plugin_id": plugin_id,
                "conversation_id": conversation_id,
                "created_at": created_at,
            },
        )
        for review in reviews:
            parts = [
                str(value).strip()
                for value in (review["title"], review["content"])
                if value is not None and str(value).strip()
            ]
            body = "\n\n".join(parts) or "（历史评论未填写内容）"
            message_id = bind.execute(
                sa.text(
                    "INSERT INTO conversation_messages "
                    "(conversation_id, author_id, reply_to_id, client_message_id, "
                    "body, format, moderation_state, hidden_at, hidden_by_id, created_at) "
                    "VALUES (:conversation_id, :author_id, NULL, :client_message_id, "
                    ":body, :format, :moderation_state, NULL, NULL, :created_at) "
                    "RETURNING id"
                ),
                {
                    "conversation_id": conversation_id,
                    "author_id": review["author_id"],
                    "client_message_id": str(
                        uuid5(NAMESPACE_URL, f"neko-market-legacy-review:{review['id']}")
                    ),
                    "body": body,
                    "format": "PLAIN",
                    "moderation_state": "VISIBLE",
                    "created_at": review["created_at"] or created_at,
                },
            ).scalar_one()
            bind.execute(
                sa.text(
                    "INSERT INTO plugin_comment_legacy_reviews (review_id, message_id) "
                    "VALUES (:review_id, :message_id)"
                ),
                {"review_id": review["id"], "message_id": message_id},
            )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM conversations WHERE kind IN "
            "('SUBMISSION_REVIEW', 'PLUGIN_COMMENTS')"
        )
    )
    op.drop_table("plugin_comment_legacy_reviews")
    op.drop_index(
        "ix_plugin_comment_threads_plugin_id", table_name="plugin_comment_threads"
    )
    op.drop_table("plugin_comment_threads")
    op.drop_index(
        "ix_submission_review_conversations_submission_id",
        table_name="submission_review_conversations",
    )
    op.drop_table("submission_review_conversations")
    if op.get_bind().dialect.name != "postgresql":
        with op.batch_alter_table("conversations") as batch_op:
            batch_op.alter_column(
                "kind",
                existing_type=sa.String(length=17),
                type_=sa.String(length=12),
                existing_nullable=False,
            )
