"""Cost ledger and versioned prompts."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantScopedMixin, TimestampMixin, UUIDPrimaryKeyMixin


class RequestUsage(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    """One row per model call. The cost and performance ledger.

    `pricing_version` is recorded so a later price change cannot silently
    re-cost history — past invoices must stay explainable.
    """

    __tablename__ = "request_usage"
    __table_args__ = (
        Index("ix_request_usage_tenant_id_created_at", "tenant_id", "created_at"),
        Index("ix_request_usage_correlation_id", "correlation_id"),
        Index("ix_request_usage_model", "model"),
        CheckConstraint("input_tokens >= 0", name="input_tokens_non_negative"),
        CheckConstraint("output_tokens >= 0", name="output_tokens_non_negative"),
        CheckConstraint("estimated_cost >= 0", name="cost_non_negative"),
    )

    user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    agent_run_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="CASCADE"), default=None
    )

    model: Mapped[str] = mapped_column(String(120), nullable=False)
    #: Which graph node made the call — how cost per node becomes measurable.
    route_selected: Mapped[str | None] = mapped_column(String(60), default=None)
    input_tokens: Mapped[int] = mapped_column(nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(nullable=False, default=0)

    #: NUMERIC, never float. Float accumulation drifts, and it drifts in
    #: whichever direction is hardest to explain on an invoice.
    estimated_cost: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0")
    )
    pricing_version: Mapped[str] = mapped_column(String(32), nullable=False)

    latency_ms: Mapped[int] = mapped_column(nullable=False, default=0)
    cache_hit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: True when a premium model was wallet-gated and the non-premium chain ran.
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    prompt_version: Mapped[str | None] = mapped_column(String(60), default=None)
    trace_id: Mapped[str | None] = mapped_column(String(128), default=None)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)


class PromptRelease(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    """A versioned prompt template for one graph node.

    A prompt edit is a code change: it gets a new row, an evaluation run, and a
    review — never an in-place edit in production.
    """

    __tablename__ = "prompt_releases"
    __table_args__ = (
        UniqueConstraint("tenant_id", "node", "version", name="uq_prompt_releases_node_version"),
        Index("ix_prompt_releases_tenant_id_node_is_active", "tenant_id", "node", "is_active"),
    )

    #: supervisor | researcher | synthesise | verifier | triage | guard
    node: Mapped[str] = mapped_column(String(60), nullable=False)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    template: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    #: Scores from the evaluation run that justified this release.
    eval_results: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
