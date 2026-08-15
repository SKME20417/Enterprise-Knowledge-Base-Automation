"""Repositories for documents, ingestion jobs, and the audit log."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import Select, select

from app.core.exceptions import AuthorizationError
from app.models.audit import AuditEvent
from app.models.documents import Document, IngestionJob
from app.models.enums import DocumentStatus
from app.repositories.base import TenantScopedRepository


class DocumentRepository(TenantScopedRepository[Document]):
    model = Document

    def _readable(self) -> Select[tuple[Document]]:
        """Scope to tenant *and* the caller's granted departments.

        Two filters, always. The tenant filter is the isolation boundary; the
        department filter is the RBAC boundary. Admins see their whole tenant
        but never another one.
        """
        stmt = self._scoped()
        if not self._ctx.is_admin:
            stmt = stmt.where(Document.department_id.in_(self._ctx.department_ids))
        return stmt

    async def get_readable(self, document_id: UUID) -> Document | None:
        result = await self._session.execute(self._readable().where(Document.id == document_id))
        return result.scalar_one_or_none()

    async def list_readable(self, *, limit: int = 50, offset: int = 0) -> list[Document]:
        limit = max(1, min(limit, 200))
        result = await self._session.execute(
            self._readable().order_by(Document.created_at.desc()).limit(limit).offset(offset)
        )
        return list(result.scalars().all())

    async def find_by_checksum(self, checksum: str) -> Document | None:
        """Dedupe support: identical bytes are ingested once."""
        result = await self._session.execute(
            self._scoped()
            .where(Document.checksum == checksum)
            .order_by(Document.version.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def assert_can_delete(self, document: Document) -> None:
        """Ownership check before destruction.

        Read access is not delete access: a department member may read a
        document they did not upload, but only its owner or a department
        manager may remove it.
        """
        if self._ctx.is_admin or document.owner_id == self._ctx.user_id:
            return
        if document.department_id in self._ctx.department_ids and self._ctx.role.value in {
            "dept_admin"
        }:
            return
        raise AuthorizationError(
            "not permitted to delete this document",
            document_id=str(document.id),
            user_id=str(self._ctx.user_id),
        )

    async def count_by_status(self, status: DocumentStatus) -> int:
        result = await self._session.execute(
            select(Document.id).where(
                Document.tenant_id == self._ctx.tenant_id, Document.status == status
            )
        )
        return len(list(result.scalars().all()))


class IngestionJobRepository(TenantScopedRepository[IngestionJob]):
    model = IngestionJob

    async def latest_for_document(self, document_id: UUID) -> IngestionJob | None:
        result = await self._session.execute(
            self._scoped()
            .where(IngestionJob.document_id == document_id)
            .order_by(IngestionJob.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()


class AuditRepository(TenantScopedRepository[AuditEvent]):
    """Append-only. The database revokes UPDATE and DELETE for the app role,
    so `delete()` here would fail at the driver even if someone called it."""

    model = AuditEvent

    async def record(self, event: AuditEvent) -> AuditEvent:
        return await self.add(event)

    async def delete(self, entity_id: UUID) -> None:
        raise AuthorizationError("audit events are append-only and cannot be deleted")
