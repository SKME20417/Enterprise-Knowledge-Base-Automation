"""Seed a development tenant, departments, users, and the Qdrant collection.

    backend/.venv/Scripts/python -m app.db.seed

Idempotent: re-running updates nothing and creates nothing twice, so it is safe
in a container entrypoint.

Runs as the database owner, which bypasses RLS by design — seeding necessarily
spans tenants.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.clients.qdrant import create_qdrant_client, ensure_collection
from app.core.config import Settings, get_settings
from app.core.context import Role
from app.core.logging import configure_logging, get_logger
from app.db.session import create_engine, create_session_factory, system_session
from app.models.tenancy import Department, Tenant, User, UserDepartment

logger = get_logger(__name__)

TENANT_SLUG = "acme"
TENANT_NAME = "Acme Corporation"

DEPARTMENTS = [
    ("hr", "Human Resources", "Policies, leave, benefits, onboarding"),
    ("finance", "Finance", "Budgets, expenses, procurement, payroll policy"),
    ("legal", "Legal", "Contracts, compliance, data protection"),
    ("operations", "Operations", "SOPs, runbooks, incident procedures"),
]

# Passwords live in Cognito, not here. `cognito_sub` is a placeholder until
# Phase 3 wires the real user pool.
USERS = [
    ("admin@acme.test", "Ada Admin", Role.ADMIN, []),
    ("hrlead@acme.test", "Hank HR", Role.DEPT_ADMIN, ["hr"]),
    ("analyst@acme.test", "Fiona Finance", Role.USER, ["finance"]),
    ("ops@acme.test", "Oscar Ops", Role.USER, ["operations", "hr"]),
]


async def seed_database(settings: Settings) -> None:
    engine = create_engine(settings)
    factory = create_session_factory(engine)

    try:
        async with system_session(factory) as session, session.begin():
            tenant = (
                await session.execute(select(Tenant).where(Tenant.slug == TENANT_SLUG))
            ).scalar_one_or_none()

            if tenant is None:
                tenant = Tenant(name=TENANT_NAME, slug=TENANT_SLUG, brand_color="#0A66C2")
                session.add(tenant)
                await session.flush()
                logger.info("seed_tenant_created", slug=TENANT_SLUG)
            else:
                logger.info("seed_tenant_exists", slug=TENANT_SLUG)

            departments: dict[str, Department] = {}
            for slug, name, description in DEPARTMENTS:
                dept = (
                    await session.execute(
                        select(Department).where(
                            Department.tenant_id == tenant.id, Department.slug == slug
                        )
                    )
                ).scalar_one_or_none()
                if dept is None:
                    dept = Department(
                        tenant_id=tenant.id, slug=slug, name=name, description=description
                    )
                    session.add(dept)
                    await session.flush()
                departments[slug] = dept

            for email, display_name, role, granted in USERS:
                user = (
                    await session.execute(
                        select(User).where(User.tenant_id == tenant.id, User.email == email)
                    )
                ).scalar_one_or_none()
                if user is None:
                    user = User(
                        tenant_id=tenant.id,
                        email=email,
                        display_name=display_name,
                        role=role,
                        cognito_sub=f"seed-{email}",
                    )
                    session.add(user)
                    await session.flush()

                for dept_slug in granted:
                    dept = departments[dept_slug]
                    exists = (
                        await session.execute(
                            select(UserDepartment).where(
                                UserDepartment.user_id == user.id,
                                UserDepartment.department_id == dept.id,
                            )
                        )
                    ).scalar_one_or_none()
                    if exists is None:
                        session.add(
                            UserDepartment(
                                tenant_id=tenant.id,
                                user_id=user.id,
                                department_id=dept.id,
                                can_manage=role is Role.DEPT_ADMIN,
                            )
                        )

            logger.info(
                "seed_complete",
                tenant=TENANT_SLUG,
                departments=len(DEPARTMENTS),
                users=len(USERS),
            )
    finally:
        await engine.dispose()


async def seed_qdrant(settings: Settings) -> None:
    client = create_qdrant_client(settings)
    try:
        created = await ensure_collection(client, settings)
        logger.info(
            "qdrant_ready",
            collection=settings.qdrant_collection,
            created=created,
            dimensions=settings.euri_embedding_dimensions,
        )
    finally:
        await client.close()


async def main() -> None:
    settings = get_settings()
    configure_logging(level=settings.log_level, json_output=False)
    await seed_database(settings)
    await seed_qdrant(settings)


if __name__ == "__main__":
    asyncio.run(main())
