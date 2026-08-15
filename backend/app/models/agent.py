"""Agent runs, tool invocations, and durable graph state.

`tool_invocations` is what makes an agent auditable in production. When an
answer is disputed months later, the question is not "what did the model say"
but "what did it look at, and was it allowed to."
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TenantScopedMixin, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum
from app.models.enums import AgentPath, AgentVerdict, ToolOutcome


class AgentRun(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    """One agent invocation, from question to verdict."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("ix_agent_runs_tenant_id_created_at", "tenant_id", "created_at"),
        Index("ix_agent_runs_correlation_id", "correlation_id"),
        CheckConstraint("tool_calls_made >= 0", name="tool_calls_non_negative"),
        CheckConstraint("iterations >= 0", name="iterations_non_negative"),
    )

    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("messages.id", ondelete="SET NULL"), default=None
    )

    path: Mapped[AgentPath] = mapped_column(
        pg_enum(AgentPath, "agent_path"),
        nullable=False,
        default=AgentPath.FAST,
    )
    verdict: Mapped[AgentVerdict] = mapped_column(
        pg_enum(AgentVerdict, "agent_verdict"),
        nullable=False,
        default=AgentVerdict.PENDING,
    )

    tool_calls_made: Mapped[int] = mapped_column(nullable=False, default=0)
    iterations: Mapped[int] = mapped_column(nullable=False, default=0)
    verify_retries: Mapped[int] = mapped_column(nullable=False, default=0)
    #: True when a budget stopped the run. A rising rate means the agent is
    #: thrashing — usually a retrieval-quality problem in an agent costume.
    budget_exhausted: Mapped[bool] = mapped_column(nullable=False, default=False)

    latency_ms: Mapped[int | None] = mapped_column(default=None)
    #: Node-by-node plan. Summaries only — never raw tool output.
    plan: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    trace_id: Mapped[str | None] = mapped_column(String(128), default=None)

    invocations: Mapped[list[ToolInvocation]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="ToolInvocation.created_at"
    )


class ToolInvocation(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    """One tool call — including denied ones.

    Denials are the important rows: a spike in them is an injection attempt in
    progress, and they are the evidence that authorisation held.
    """

    __tablename__ = "tool_invocations"
    __table_args__ = (
        Index("ix_tool_invocations_tenant_id_created_at", "tenant_id", "created_at"),
        Index("ix_tool_invocations_tool_name_outcome", "tool_name", "outcome"),
        Index("ix_tool_invocations_correlation_id", "correlation_id"),
        CheckConstraint("sequence >= 0", name="sequence_non_negative"),
    )

    agent_run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(nullable=False, default=0)
    node: Mapped[str | None] = mapped_column(String(60), default=None)
    tool_name: Mapped[str] = mapped_column(String(80), nullable=False)

    #: Arguments *after* Pydantic validation — never the raw model output,
    #: which is attacker-influenceable text.
    arguments: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    #: A short summary. Storing full results would persist content the caller
    #: may not be entitled to see in aggregate.
    result_summary: Mapped[str | None] = mapped_column(Text, default=None)
    result_count: Mapped[int | None] = mapped_column(default=None)

    outcome: Mapped[ToolOutcome] = mapped_column(
        pg_enum(ToolOutcome, "tool_outcome"),
        nullable=False,
        default=ToolOutcome.OK,
    )
    #: Why authorisation was refused, when it was.
    denial_reason: Mapped[str | None] = mapped_column(String(300), default=None)
    latency_ms: Mapped[int | None] = mapped_column(default=None)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)

    run: Mapped[AgentRun] = relationship(back_populates="invocations")


class AgentCheckpoint(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    """Durable LangGraph state, so a conversation survives task replacement.

    Deliberately does NOT persist `TenantContext`: grants can be revoked
    between turns, so context is re-derived from the live JWT on every resume.
    """

    __tablename__ = "agent_checkpoints"
    __table_args__ = (
        UniqueConstraint("conversation_id", "checkpoint_key", name="uq_agent_checkpoints_conv_key"),
        Index("ix_agent_checkpoints_tenant_id_conversation_id", "tenant_id", "conversation_id"),
    )

    conversation_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    checkpoint_key: Mapped[str] = mapped_column(String(128), nullable=False)
    state: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
