"""Documents and their ingestion lifecycle."""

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
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TenantScopedMixin, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum
from app.models.enums import DocumentStatus, IngestionJobStatus, Modality


class Document(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    """A source file plus its ingestion metadata.

    The S3 key is server-generated from UUIDs, never from the uploaded
    filename, so a hostile filename cannot become a hostile object key.
    """

    __tablename__ = "documents"
    __table_args__ = (
        # Dedupe: the same bytes at the same version are ingested once.
        UniqueConstraint(
            "tenant_id", "checksum", "version", name="uq_documents_tenant_id_checksum_version"
        ),
        Index(
            "ix_documents_tenant_id_department_id_status", "tenant_id", "department_id", "status"
        ),
        Index("ix_documents_tenant_id_created_at", "tenant_id", "created_at"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("size_bytes >= 0", name="size_non_negative"),
        CheckConstraint("chunk_count >= 0", name="chunk_count_non_negative"),
    )

    department_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("departments.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    #: Original filename as supplied, retained for display and citation only.
    original_filename: Mapped[str] = mapped_column(String(500), nullable=False)
    content_type: Mapped[str] = mapped_column(String(200), nullable=False)
    size_bytes: Mapped[int] = mapped_column(nullable=False, default=0)
    #: Server-generated: {tenant}/{department}/{document}/raw/...
    s3_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(nullable=False, default=1)

    status: Mapped[DocumentStatus] = mapped_column(
        pg_enum(DocumentStatus, "document_status"),
        nullable=False,
        default=DocumentStatus.PENDING,
    )
    modality: Mapped[Modality] = mapped_column(
        pg_enum(Modality, "modality"),
        nullable=False,
        default=Modality.TEXT,
    )
    language: Mapped[str | None] = mapped_column(String(8), default=None)
    page_count: Mapped[int | None] = mapped_column(default=None)
    chunk_count: Mapped[int] = mapped_column(nullable=False, default=0)

    #: Which embedding model produced this document's vectors. Required to run
    #: a re-index incrementally when the model changes.
    embedding_model: Mapped[str | None] = mapped_column(String(120), default=None)
    embedding_dimensions: Mapped[int | None] = mapped_column(default=None)

    #: Why the injection scanner held this back, if it did.
    quarantine_reason: Mapped[str | None] = mapped_column(Text, default=None)
    #: Poisoning defence — unreviewed recent uploads rank below approved docs.
    trust_score: Mapped[float] = mapped_column(nullable=False, default=0.5)

    jobs: Mapped[list[IngestionJob]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )
    department: Mapped[Any] = relationship("Department", back_populates="documents")


class IngestionJob(Base, UUIDPrimaryKeyMixin, TenantScopedMixin, TimestampMixin):
    """One attempt to parse, chunk, embed, and index a document."""

    __tablename__ = "ingestion_jobs"
    __table_args__ = (
        Index("ix_ingestion_jobs_tenant_id_status", "tenant_id", "status"),
        Index("ix_ingestion_jobs_document_id_created_at", "document_id", "created_at"),
        CheckConstraint("attempt >= 1", name="attempt_positive"),
    )

    document_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[IngestionJobStatus] = mapped_column(
        pg_enum(IngestionJobStatus, "ingestion_job_status"),
        nullable=False,
        default=IngestionJobStatus.PENDING,
    )
    attempt: Mapped[int] = mapped_column(nullable=False, default=1)
    stage: Mapped[str | None] = mapped_column(String(80), default=None)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    #: Operator-facing failure detail. Never returned to an end user.
    error_detail: Mapped[str | None] = mapped_column(Text, default=None)
    correlation_id: Mapped[str | None] = mapped_column(String(64), default=None, index=True)

    document: Mapped[Document] = relationship(back_populates="jobs")
