"""Conversations, messages, citations, and user feedback."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TenantScopedMixin, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum
from app.models.enums import FeedbackRating, MessageRole


class Conversation(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    __tablename__ = "conversations"
    __table_args__ = (
        Index(
            "ix_conversations_tenant_id_user_id_created_at", "tenant_id", "user_id", "created_at"
        ),
    )

    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str | None] = mapped_column(String(300), default=None)

    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Message.created_at",
    )


class Message(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    """One turn. Assistant turns carry validated citations and confidence."""

    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_conversation_id_created_at", "conversation_id", "created_at"),
    )

    conversation_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[MessageRole] = mapped_column(
        pg_enum(MessageRole, "message_role"),
        nullable=False,
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)

    #: Server-validated citations only. A citation the model proposed but that
    #: did not match a gathered chunk never reaches this column.
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    #: Computed from retrieval scores and citation coverage — never
    #: self-reported by the model.
    confidence: Mapped[float | None] = mapped_column(default=None)
    #: Which prompt template produced this answer, for reproducibility.
    prompt_release_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("prompt_releases.id", ondelete="SET NULL"), default=None
    )
    correlation_id: Mapped[str | None] = mapped_column(String(64), default=None, index=True)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    feedback: Mapped[list[UserFeedback]] = relationship(
        back_populates="message", cascade="all, delete-orphan"
    )


class UserFeedback(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    """Thumbs and free text, forwarded to LangSmith for evaluation."""

    __tablename__ = "user_feedback"
    __table_args__ = (Index("ix_user_feedback_tenant_id_created_at", "tenant_id", "created_at"),)

    message_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    rating: Mapped[FeedbackRating] = mapped_column(
        pg_enum(FeedbackRating, "feedback_rating"),
        nullable=False,
    )
    comment: Mapped[str | None] = mapped_column(Text, default=None)

    message: Mapped[Message] = relationship(back_populates="feedback")
