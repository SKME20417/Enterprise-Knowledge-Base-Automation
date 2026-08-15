"""Identity and authorisation context.

`TenantContext` is the authorisation boundary for the entire system. It is
built server-side from a verified JWT and is **never** derived from model
output, request bodies, or a persisted checkpoint.

Every tool and every repository takes it as a keyword-only argument, so a data
access without a tenant scope is a type error rather than a silent breach.
"""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import NewType
from uuid import UUID

# Distinct types over bare UUID. Passing a user_id where a tenant_id belongs
# should fail type-checking, not produce a cross-tenant query.
TenantId = NewType("TenantId", UUID)
UserId = NewType("UserId", UUID)
DepartmentId = NewType("DepartmentId", UUID)
DocumentId = NewType("DocumentId", UUID)
ConversationId = NewType("ConversationId", UUID)


class Role(StrEnum):
    """Mirrors Cognito groups. Ordered least to most privileged."""

    USER = "user"
    DEPT_ADMIN = "dept_admin"
    ADMIN = "admin"


_ROLE_RANK = {Role.USER: 0, Role.DEPT_ADMIN: 1, Role.ADMIN: 2}


@dataclass(frozen=True, slots=True)
class TenantContext:
    """Who is asking, and what they are allowed to see.

    Frozen on purpose: nothing downstream may widen its own permissions.
    """

    tenant_id: TenantId
    user_id: UserId
    role: Role
    #: Departments this user has been granted. Empty means no document access.
    department_ids: frozenset[DepartmentId]
    correlation_id: str

    def has_role(self, minimum: Role) -> bool:
        return _ROLE_RANK[self.role] >= _ROLE_RANK[minimum]

    @property
    def is_admin(self) -> bool:
        return self.role is Role.ADMIN

    def can_access_department(self, department_id: DepartmentId) -> bool:
        """Tenant admins see every department in their own tenant.

        Note this says nothing about *other* tenants: the tenant filter is
        applied separately and unconditionally.
        """
        if self.is_admin:
            return True
        return department_id in self.department_ids

    def accessible_departments(
        self, all_in_tenant: frozenset[DepartmentId]
    ) -> frozenset[DepartmentId]:
        return all_in_tenant if self.is_admin else self.department_ids & all_in_tenant


def uuid7() -> UUID:
    """Time-ordered UUID (RFC 9562 v7).

    Chosen over uuid4 for primary keys: values sort by creation time, which
    keeps B-tree inserts near the right edge of the index instead of scattering
    writes across the whole tree. Not sequential enough to be enumerable.

    Stdlib gains `uuid.uuid7()` in 3.14; this is the interim implementation.
    """
    unix_ms = int(time.time() * 1000)
    rand = secrets.token_bytes(10)
    value = bytearray(16)
    value[0:6] = unix_ms.to_bytes(6, "big")
    value[6] = 0x70 | (rand[0] & 0x0F)  # version 7
    value[7] = rand[1]
    value[8] = 0x80 | (rand[2] & 0x3F)  # RFC 4122 variant
    value[9:16] = rand[3:10]
    return UUID(bytes=bytes(value))
