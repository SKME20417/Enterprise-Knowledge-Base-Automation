"""Domain enumerations.

Each is mirrored by a native Postgres enum type so the database rejects an
invalid value even if something writes to it outside the application.
"""

from __future__ import annotations

from enum import StrEnum


class DocumentStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    INDEXED = "indexed"
    #: Held back by the indirect-injection scanner, awaiting admin review.
    QUARANTINED = "quarantined"
    FAILED = "failed"


class IngestionJobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    #: Exhausted its retries; needs a human.
    DEAD_LETTER = "dead_letter"


class Modality(StrEnum):
    TEXT = "text"
    TABLE = "table"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class AgentVerdict(StrEnum):
    PENDING = "pending"
    GROUNDED = "grounded"
    #: Not enough evidence — produced the canonical refusal.
    INSUFFICIENT = "insufficient"
    #: Question was ambiguous — asked a clarifying question instead.
    AMBIGUOUS = "ambiguous"
    #: Ran out of tool calls, iterations, or wall clock.
    BUDGET_EXHAUSTED = "budget_exhausted"


class AgentPath(StrEnum):
    """Which route a request took. Drives the fast-path ratio metric."""

    FAST = "fast"
    AGENT = "agent"
    CACHE = "cache"


class ToolOutcome(StrEnum):
    OK = "ok"
    #: Authorisation denied — a spike in these is an injection-attempt signal.
    DENIED = "denied"
    ERROR = "error"


class FeedbackRating(StrEnum):
    UP = "up"
    DOWN = "down"


class AuditAction(StrEnum):
    LOGIN_SUCCESS = "login_success"
    LOGIN_FAILURE = "login_failure"
    TOKEN_REJECTED = "token_rejected"  # noqa: S105 - an audit action name, not a credential
    DOCUMENT_UPLOADED = "document_uploaded"
    DOCUMENT_DELETED = "document_deleted"
    DOCUMENT_QUARANTINED = "document_quarantined"
    DOCUMENT_RELEASED = "document_released"
    GRANT_ADDED = "grant_added"
    GRANT_REVOKED = "grant_revoked"
    CROSS_TENANT_ATTEMPT = "cross_tenant_attempt"
    TOOL_DENIED = "tool_denied"
    GUARDRAIL_BLOCK = "guardrail_block"
    PROMPT_RELEASED = "prompt_released"


class AuditSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"
