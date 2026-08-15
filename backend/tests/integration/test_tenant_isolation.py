"""Tenant isolation — the highest-value tests in this repository.

Two independent layers must both hold:

1. The **repository** always applies a tenant filter.
2. **Row-level security** blocks the query even if layer 1 is bypassed.

Layer 2 is what makes layer 1 survivable. These tests are permanent: never
skipped, never marked xfail. If one is flaky, the isolation is flaky.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.context import Role, TenantId, UserId
from app.core.exceptions import AuthorizationError
from app.db.session import system_session, tenant_session
from app.models.tenancy import Department, User
from app.repositories.tenancy import DepartmentRepository, TenantDirectory, UserRepository
from tests.conftest import make_ctx


class TestRepositoryScoping:
    async def test_cannot_read_another_tenants_row(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        a, b = seeded["a"], seeded["b"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        async with tenant_session(session_factory, ctx) as session:
            repo = DepartmentRepository(session, ctx)
            # Tenant B's HR department, requested by a tenant-A admin.
            assert await repo.get(b["hr"]) is None
            # ...while their own resolves fine, proving the query works at all.
            assert await repo.get(a["hr"]) is not None

    async def test_list_never_crosses_tenants(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        a, b = seeded["a"], seeded["b"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        async with tenant_session(session_factory, ctx) as session:
            departments = await DepartmentRepository(session, ctx).list(limit=200)

        ids = {d.id for d in departments}
        assert b["hr"] not in ids
        assert b["finance"] not in ids
        assert all(d.tenant_id == a["tenant_id"] for d in departments)

    async def test_get_or_raise_on_foreign_row_raises_not_found_shaped_error(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        """A foreign row is indistinguishable from a missing one.

        The API renders both as 404: confirming existence to someone who cannot
        read the row is itself a disclosure.
        """
        a, b = seeded["a"], seeded["b"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        async with tenant_session(session_factory, ctx) as session:
            with pytest.raises(AuthorizationError):
                await DepartmentRepository(session, ctx).get_or_raise(b["hr"])

    async def test_insert_is_forced_into_the_callers_tenant(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        """A caller does not get to choose which tenant they write into.

        Even when the object arrives pre-stamped with someone else's tenant_id,
        the repository overwrites it rather than trusting it.
        """
        a, b = seeded["a"], seeded["b"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        async with tenant_session(session_factory, ctx) as session:
            repo = DepartmentRepository(session, ctx)
            hostile = Department(tenant_id=b["tenant_id"], slug="smuggled", name="Smuggled")
            saved = await repo.add(hostile)
            assert saved.tenant_id == a["tenant_id"]

    async def test_delete_of_a_foreign_row_raises(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        a, b = seeded["a"], seeded["b"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        async with tenant_session(session_factory, ctx) as session:
            with pytest.raises(AuthorizationError):
                await DepartmentRepository(session, ctx).delete(b["hr"])

    async def test_count_is_tenant_scoped(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        a = seeded["a"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)
        async with tenant_session(session_factory, ctx) as session:
            assert await DepartmentRepository(session, ctx).count() == 2


class TestRowLevelSecurity:
    """Layer 2: the database refuses, even when the application does not."""

    async def test_raw_sql_without_a_tenant_filter_still_cannot_cross_tenants(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        """The scenario RLS exists for.

        This query has no WHERE clause at all — exactly what a future
        repository bug would produce. RLS must still confine it.
        """
        a, b = seeded["a"], seeded["b"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        async with tenant_session(session_factory, ctx) as session:
            rows = (await session.execute(text("SELECT tenant_id FROM departments"))).all()

        seen = {row[0] for row in rows}
        assert seen == {a["tenant_id"]}, "RLS did not confine an unfiltered query"
        assert b["tenant_id"] not in seen

    async def test_rls_applies_to_every_tenant_scoped_table(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        a = seeded["a"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        async with tenant_session(session_factory, ctx) as session:
            unprotected = (
                (
                    await session.execute(
                        text(
                            "SELECT relname FROM pg_class "
                            "WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' "
                            "AND NOT relrowsecurity AND relname <> 'alembic_version'"
                        )
                    )
                )
                .scalars()
                .all()
            )

        assert list(unprotected) == [], f"tables without RLS: {list(unprotected)}"

    async def test_writing_into_another_tenant_is_rejected_by_the_database(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        """WITH CHECK blocks the insert even when the ORM is bypassed."""
        a, b = seeded["a"], seeded["b"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        with pytest.raises(ProgrammingError):
            async with tenant_session(session_factory, ctx) as session:
                await session.execute(
                    text(
                        "INSERT INTO departments "
                        "(id, tenant_id, slug, name, created_at, updated_at) "
                        "VALUES (gen_random_uuid(), :other, 'sneaky', 'Sneaky', now(), now())"
                    ),
                    {"other": b["tenant_id"]},
                )

    async def test_policy_fails_closed_when_no_tenant_is_bound(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        """Unset `app.tenant_id` must yield zero rows, not every row.

        `current_setting(..., true)` returns NULL, the comparison is NULL, and
        nothing matches. A policy that failed *open* here would be worse than
        no policy, because it would look like protection.
        """
        async with system_session(session_factory) as session, session.begin():
            await session.execute(text("SET LOCAL ROLE ekba_app"))
            rows = (await session.execute(text("SELECT id FROM departments"))).all()

        assert rows == []

    async def test_audit_events_cannot_be_deleted_by_the_app_role(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        """Append-only is enforced by grants, not by convention."""
        a = seeded["a"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        with pytest.raises(ProgrammingError):
            async with tenant_session(session_factory, ctx) as session:
                await session.execute(text("DELETE FROM audit_events"))

    async def test_app_role_is_not_the_table_owner(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        """Owners and superusers bypass RLS.

        If the application ever ran as the owner, every policy above would be
        decorative — so assert the role actually switched.
        """
        a = seeded["a"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        async with tenant_session(session_factory, ctx) as session:
            current = (await session.execute(text("SELECT current_user"))).scalar_one()
            is_super = (
                await session.execute(
                    text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
                )
            ).scalar_one()

        assert current == "ekba_app"
        assert is_super is False


class TestDepartmentScoping:
    async def test_member_without_a_grant_cannot_read_that_department(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        """RBAC boundary, distinct from the tenant boundary.

        The member is in the right tenant and Finance exists — they simply have
        no grant to it.
        """
        from app.models.documents import Document
        from app.repositories.documents import DocumentRepository

        a = seeded["a"]
        member_ctx = make_ctx(
            a["tenant_id"], a["member_id"], role=Role.USER, departments=frozenset({a["hr"]})
        )
        admin_ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        async with tenant_session(session_factory, admin_ctx) as session:
            repo = DocumentRepository(session, admin_ctx)
            for dept, name in ((a["hr"], "leave-policy.pdf"), (a["finance"], "salaries.xlsx")):
                await repo.add(
                    Document(
                        tenant_id=a["tenant_id"],
                        department_id=dept,
                        owner_id=a["admin_id"],
                        original_filename=name,
                        content_type="application/pdf",
                        s3_key=f"{a['tenant_id']}/{dept}/{name}",
                        checksum=f"sum-{name}",
                    )
                )

        async with tenant_session(session_factory, member_ctx) as session:
            visible = await DocumentRepository(session, member_ctx).list_readable()

        names = {d.original_filename for d in visible}
        assert "leave-policy.pdf" in names
        assert "salaries.xlsx" not in names, "read a department the user has no grant to"

    async def test_admin_sees_the_whole_tenant_but_not_other_tenants(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        a = seeded["a"]
        admin_ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        async with tenant_session(session_factory, admin_ctx) as session:
            departments = await DepartmentRepository(session, admin_ctx).all_ids()

        assert a["hr"] in departments
        assert a["finance"] in departments
        assert seeded["b"]["hr"] not in departments


class TestContextResolution:
    async def test_context_is_built_from_the_database_not_from_claims(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        """Grants are read live.

        A token minted before a grant was revoked must not still carry it, so
        the context comes from the grant table on every request.
        """
        a = seeded["a"]
        async with system_session(session_factory) as session:
            directory = TenantDirectory(session)
            user = await session.get(User, a["member_id"])
            assert user is not None
            ctx = await directory.build_context(user.cognito_sub, "corr-1")

        assert ctx is not None
        assert ctx.tenant_id == a["tenant_id"]
        assert ctx.role is Role.USER
        assert ctx.department_ids == frozenset({a["hr"]})
        assert not ctx.can_access_department(a["finance"])

    async def test_unknown_subject_yields_no_context(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        async with system_session(session_factory) as session:
            assert await TenantDirectory(session).build_context("nobody", "corr-2") is None

    async def test_user_repository_lookup_is_tenant_scoped(
        self, session_factory: async_sessionmaker[AsyncSession], seeded: dict
    ) -> None:
        a, b = seeded["a"], seeded["b"]
        ctx = make_ctx(a["tenant_id"], a["admin_id"], role=Role.ADMIN)

        async with tenant_session(session_factory, ctx) as session:
            repo = UserRepository(session, ctx)
            assert await repo.get(b["member_id"]) is None
            assert await repo.get(a["member_id"]) is not None


class TestUnscopedConstruction:
    def test_repository_cannot_be_built_without_a_context(self) -> None:
        """Structural, not conventional.

        `ctx` is a required positional parameter, so an unscoped repository is
        a TypeError rather than a silent full-table read.
        """
        with pytest.raises(TypeError):
            DepartmentRepository()  # type: ignore[call-arg]

    def test_context_is_immutable(self) -> None:
        """Nothing downstream may widen its own permissions."""
        ctx = make_ctx(TenantId(__import__("uuid").uuid4()), UserId(__import__("uuid").uuid4()))
        with pytest.raises((AttributeError, TypeError)):
            ctx.tenant_id = TenantId(__import__("uuid").uuid4())  # type: ignore[misc]
