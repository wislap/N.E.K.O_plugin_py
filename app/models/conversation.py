from __future__ import annotations

import enum

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.core.database import Base
from app.core.time import utc_now


class ConversationKind(str, enum.Enum):
    PLUGIN_ISSUE = "plugin_issue"
    SUBMISSION_REVIEW = "submission_review"
    PLUGIN_COMMENTS = "plugin_comments"
    REVIEW_FINDING = "review_finding"


class PluginIssueState(str, enum.Enum):
    OPEN = "open"
    CLOSED = "closed"


class MessageFormat(str, enum.Enum):
    PLAIN = "plain"


class MessageModerationState(str, enum.Enum):
    VISIBLE = "visible"
    HIDDEN = "hidden"


class ModerationAction(str, enum.Enum):
    HIDE = "hide"
    UNHIDE = "unhide"


class Conversation(Base):
    __tablename__ = "conversations"

    id = Column(Integer, primary_key=True)
    kind = Column(Enum(ConversationKind), nullable=False, index=True)
    message_count = Column(Integer, nullable=False, default=0)
    last_message_at = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    messages = relationship(
        "ConversationMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="ConversationMessage.id",
    )
    plugin_issue = relationship(
        "PluginIssue",
        back_populates="conversation",
        uselist=False,
    )
    submission_review = relationship(
        "SubmissionReviewConversation",
        back_populates="conversation",
        uselist=False,
    )
    plugin_comments = relationship(
        "PluginCommentThread",
        back_populates="conversation",
        uselist=False,
    )
    review_finding = relationship(
        "ReviewFindingConversation",
        back_populates="conversation",
        uselist=False,
    )


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "conversation_id",
            name="uq_conversation_messages_id_conversation",
        ),
        UniqueConstraint(
            "author_id",
            "client_message_id",
            name="uq_conversation_messages_author_client_id",
        ),
        ForeignKeyConstraint(
            ["reply_to_id", "conversation_id"],
            ["conversation_messages.id", "conversation_messages.conversation_id"],
            name="fk_conversation_messages_reply_same_conversation",
        ),
        Index(
            "ix_conversation_messages_conversation_id_id",
            "conversation_id",
            "id",
        ),
    )

    id = Column(Integer, primary_key=True)
    conversation_id = Column(
        Integer,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    author_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    reply_to_id = Column(Integer, nullable=True)
    client_message_id = Column(String(36), nullable=False)
    body = Column(Text, nullable=False)
    format = Column(Enum(MessageFormat), nullable=False, default=MessageFormat.PLAIN)
    moderation_state = Column(
        Enum(MessageModerationState),
        nullable=False,
        default=MessageModerationState.VISIBLE,
        index=True,
    )
    hidden_at = Column(DateTime, nullable=True)
    hidden_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    conversation = relationship("Conversation", back_populates="messages")
    author = relationship("User", foreign_keys=[author_id])
    hidden_by = relationship("User", foreign_keys=[hidden_by_id])
    moderation_events = relationship(
        "MessageModerationEvent",
        back_populates="message",
        cascade="all, delete-orphan",
    )


class PluginIssue(Base):
    __tablename__ = "plugin_issues"
    __table_args__ = (
        UniqueConstraint("conversation_id", name="uq_plugin_issues_conversation_id"),
        UniqueConstraint(
            "author_id",
            "client_request_id",
            name="uq_plugin_issues_author_client_request_id",
        ),
        Index("ix_plugin_issues_plugin_state_id", "plugin_id", "state", "id"),
        Index("ix_plugin_issues_plugin_id_id", "plugin_id", "id"),
    )

    id = Column(Integer, primary_key=True)
    plugin_id = Column(
        Integer,
        ForeignKey("plugins.id", ondelete="CASCADE"),
        nullable=False,
    )
    conversation_id = Column(
        Integer,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    author_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    client_request_id = Column(String(36), nullable=False)
    title = Column(String(200), nullable=False)
    state = Column(Enum(PluginIssueState), nullable=False, default=PluginIssueState.OPEN)
    is_hidden = Column(Boolean, nullable=False, default=False, server_default="false")
    hidden_at = Column(DateTime, nullable=True)
    hidden_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    closed_at = Column(DateTime, nullable=True)
    closed_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    plugin = relationship("Plugin", back_populates="issues")
    conversation = relationship(
        "Conversation",
        back_populates="plugin_issue",
        cascade="all, delete-orphan",
        single_parent=True,
    )
    author = relationship("User", foreign_keys=[author_id])
    closed_by = relationship("User", foreign_keys=[closed_by_id])
    hidden_by = relationship("User", foreign_keys=[hidden_by_id])
    moderation_events = relationship(
        "PluginIssueModerationEvent",
        back_populates="issue",
        cascade="all, delete-orphan",
    )


class SubmissionReviewConversation(Base):
    __tablename__ = "submission_review_conversations"

    id = Column(Integer, primary_key=True)
    submission_id = Column(
        Integer,
        ForeignKey("plugin_submissions.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    conversation_id = Column(
        Integer,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    created_at = Column(DateTime, nullable=False, default=utc_now)

    submission = relationship("PluginSubmission")
    conversation = relationship(
        "Conversation",
        back_populates="submission_review",
        cascade="all, delete-orphan",
        single_parent=True,
    )


class ReviewFindingConversation(Base):
    """Lazily created link between a review finding and its conversation.

    Mirrors ``SubmissionReviewConversation``: most findings never grow a thread,
    so the row only appears the first time somebody speaks. ``plugin_review_comments``
    keeps no ``conversation_id`` column.
    """

    __tablename__ = "review_finding_conversations"

    id = Column(Integer, primary_key=True)
    comment_id = Column(
        Integer,
        ForeignKey("plugin_review_comments.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    conversation_id = Column(
        Integer,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    created_at = Column(DateTime, nullable=False, default=utc_now)

    comment = relationship("PluginReviewComment")
    conversation = relationship(
        "Conversation",
        back_populates="review_finding",
        cascade="all, delete-orphan",
        single_parent=True,
    )


class PluginCommentThread(Base):
    __tablename__ = "plugin_comment_threads"

    id = Column(Integer, primary_key=True)
    plugin_id = Column(
        Integer,
        ForeignKey("plugins.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    conversation_id = Column(
        Integer,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    created_at = Column(DateTime, nullable=False, default=utc_now)

    plugin = relationship("Plugin")
    conversation = relationship(
        "Conversation",
        back_populates="plugin_comments",
        cascade="all, delete-orphan",
        single_parent=True,
    )


class PluginCommentLegacyReview(Base):
    __tablename__ = "plugin_comment_legacy_reviews"

    review_id = Column(
        Integer,
        ForeignKey("reviews.id", ondelete="CASCADE"),
        primary_key=True,
    )
    message_id = Column(
        Integer,
        ForeignKey("conversation_messages.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )

    review = relationship("Review")
    message = relationship("ConversationMessage")


class PluginIssueModerationEvent(Base):
    __tablename__ = "plugin_issue_moderation_events"
    __table_args__ = (
        Index("ix_plugin_issue_moderation_events_issue_id_id", "issue_id", "id"),
    )

    id = Column(Integer, primary_key=True)
    issue_id = Column(
        Integer,
        ForeignKey("plugin_issues.id", ondelete="CASCADE"),
        nullable=False,
    )
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    action = Column(Enum(ModerationAction), nullable=False)
    reason = Column(String(500), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    issue = relationship("PluginIssue", back_populates="moderation_events")
    actor = relationship("User")


class MessageModerationEvent(Base):
    __tablename__ = "message_moderation_events"
    __table_args__ = (
        Index("ix_message_moderation_events_message_id_id", "message_id", "id"),
    )

    id = Column(Integer, primary_key=True)
    message_id = Column(
        Integer,
        ForeignKey("conversation_messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    action = Column(Enum(ModerationAction), nullable=False)
    reason = Column(String(500), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    message = relationship("ConversationMessage", back_populates="moderation_events")
    actor = relationship("User")
