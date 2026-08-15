"""SQLAlchemy models.

Every model is imported here so `Base.metadata` is complete when Alembic runs
autogenerate. A model that is not imported is invisible to migrations, which
shows up as a table that exists in code and not in the database.
"""

from app.models.agent import AgentCheckpoint, AgentRun, ToolInvocation
from app.models.audit import AuditEvent
from app.models.conversations import Conversation, Message, UserFeedback
from app.models.documents import Document, IngestionJob
from app.models.enums import (
    AgentPath,
    AgentVerdict,
    AuditAction,
    AuditSeverity,
    DocumentStatus,
    FeedbackRating,
    IngestionJobStatus,
    MessageRole,
    Modality,
    ToolOutcome,
)
from app.models.tenancy import Department, Tenant, User, UserDepartment
from app.models.usage import PromptRelease, RequestUsage

__all__ = [
    "AgentCheckpoint",
    "AgentPath",
    "AgentRun",
    "AgentVerdict",
    "AuditAction",
    "AuditEvent",
    "AuditSeverity",
    "Conversation",
    "Department",
    "Document",
    "DocumentStatus",
    "FeedbackRating",
    "IngestionJob",
    "IngestionJobStatus",
    "Message",
    "MessageRole",
    "Modality",
    "PromptRelease",
    "RequestUsage",
    "Tenant",
    "ToolInvocation",
    "ToolOutcome",
    "User",
    "UserDepartment",
    "UserFeedback",
]

#: Tables that carry `tenant_id` and therefore get an RLS policy.
TENANT_SCOPED_TABLES = [
    "departments",
    "users",
    "user_departments",
    "documents",
    "ingestion_jobs",
    "conversations",
    "messages",
    "user_feedback",
    "agent_runs",
    "tool_invocations",
    "agent_checkpoints",
    "request_usage",
    "prompt_releases",
    "audit_events",
]
