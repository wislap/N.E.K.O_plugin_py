"""add shared conversations and plugin issues

Revision ID: 20260815_0001
Revises: 20260812_0001
"""

import sqlalchemy as sa

from alembic import op


revision = "20260815_0001"
down_revision = "20260812_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conversation_kind = sa.Enum("PLUGIN_ISSUE", name="conversationkind")
    issue_state = sa.Enum("OPEN", "CLOSED", name="pluginissuestate")
    message_format = sa.Enum("PLAIN", name="messageformat")
    moderation_state = sa.Enum("VISIBLE", "HIDDEN", name="messagemoderationstate")
    moderation_action = sa.Enum("HIDE", "UNHIDE", name="moderationaction")

    op.create_table(
        "conversations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", conversation_kind, nullable=False),
        sa.Column("message_count", sa.Integer(), nullable=False),
        sa.Column("last_message_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_conversations_kind", "conversations", ["kind"])
    op.create_index(
        "ix_conversations_last_message_at", "conversations", ["last_message_at"]
    )

    op.create_table(
        "plugin_issues",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("plugin_id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("client_request_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("state", issue_state, nullable=False),
        sa.Column(
            "is_hidden",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("hidden_at", sa.DateTime(), nullable=True),
        sa.Column("hidden_by_id", sa.Integer(), nullable=True),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.Column("closed_by_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["closed_by_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["hidden_by_id"], ["users.id"]),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["plugin_id"], ["plugins.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "author_id",
            "client_request_id",
            name="uq_plugin_issues_author_client_request_id",
        ),
        sa.UniqueConstraint("conversation_id", name="uq_plugin_issues_conversation_id"),
    )
    op.create_index(
        "ix_plugin_issues_plugin_state_id",
        "plugin_issues",
        ["plugin_id", "state", "id"],
    )
    op.create_index(
        "ix_plugin_issues_plugin_id_id",
        "plugin_issues",
        ["plugin_id", "id"],
    )

    op.create_table(
        "plugin_issue_moderation_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("issue_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("action", moderation_action, nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"]),
        sa.ForeignKeyConstraint(
            ["issue_id"], ["plugin_issues.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_plugin_issue_moderation_events_issue_id_id",
        "plugin_issue_moderation_events",
        ["issue_id", "id"],
    )

    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("reply_to_id", sa.Integer(), nullable=True),
        sa.Column("client_message_id", sa.String(length=36), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("format", message_format, nullable=False),
        sa.Column("moderation_state", moderation_state, nullable=False),
        sa.Column("hidden_at", sa.DateTime(), nullable=True),
        sa.Column("hidden_by_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"]),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["conversations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["hidden_by_id"], ["users.id"]),
        sa.ForeignKeyConstraint(
            ["reply_to_id", "conversation_id"],
            ["conversation_messages.id", "conversation_messages.conversation_id"],
            name="fk_conversation_messages_reply_same_conversation",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "author_id",
            "client_message_id",
            name="uq_conversation_messages_author_client_id",
        ),
        sa.UniqueConstraint(
            "id",
            "conversation_id",
            name="uq_conversation_messages_id_conversation",
        ),
    )
    op.create_index(
        "ix_conversation_messages_author_id", "conversation_messages", ["author_id"]
    )
    op.create_index(
        "ix_conversation_messages_conversation_id_id",
        "conversation_messages",
        ["conversation_id", "id"],
    )
    op.create_index(
        "ix_conversation_messages_moderation_state",
        "conversation_messages",
        ["moderation_state"],
    )

    op.create_table(
        "message_moderation_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=False),
        sa.Column("action", moderation_action, nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"]),
        sa.ForeignKeyConstraint(
            ["message_id"], ["conversation_messages.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_message_moderation_events_message_id_id",
        "message_moderation_events",
        ["message_id", "id"],
    )


def downgrade() -> None:
    op.drop_table("message_moderation_events")
    op.drop_table("conversation_messages")
    op.drop_table("plugin_issue_moderation_events")
    op.drop_table("plugin_issues")
    op.drop_table("conversations")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for enum_name in (
            "moderationaction",
            "messagemoderationstate",
            "messageformat",
            "pluginissuestate",
            "conversationkind",
        ):
            op.execute(sa.text(f'DROP TYPE IF EXISTS "{enum_name}"'))
