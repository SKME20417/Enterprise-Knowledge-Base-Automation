"""Row-level security and the append-only audit log

Defence in depth behind application-level tenant filtering. If a repository
ever ships without its filter, the database still refuses to return another
tenant's rows.

How it works:

* A non-owner role `ekba_app` holds the application's DML grants. This matters
  because table owners — and superusers — **bypass RLS entirely**. Policies
  attached to a table the app owns would be decorative.
* Each request does `SET LOCAL ROLE ekba_app` plus
  `set_config('app.tenant_id', …, true)`; both are transaction-scoped, so a
  value cannot leak to the next request that borrows the same pooled
  connection.
* Policies compare `tenant_id` to that setting. When it is unset,
  `current_setting(…, true)` returns NULL, the comparison is NULL, and no rows
  match — the policy fails **closed**.
* Migrations, seeding, and reconciliation connect as the owner and simply never
  `SET ROLE`, so they retain full visibility.

Revision ID: a1b2c3d4e5f6
Revises: 1024e37cdba1
Create Date: 2026-08-15
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: str | None = "1024e37cdba1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "ekba_app"

# Tables carrying tenant_id.
TENANT_TABLES = (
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
)

# Append-only: no UPDATE, no DELETE. An audit log that can be edited is not an
# audit log.
APPEND_ONLY_TABLES = ("audit_events",)


def upgrade() -> None:
    # NOLOGIN: the app authenticates as the owner and switches with SET ROLE,
    # so this role needs no password of its own to manage or rotate.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                CREATE ROLE {APP_ROLE} NOLOGIN;
            END IF;
        END
        $$;
        """
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")

    for table in TENANT_TABLES:
        if table in APPEND_ONLY_TABLES:
            op.execute(f"GRANT SELECT, INSERT ON {table} TO {APP_ROLE}")
        else:
            op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {APP_ROLE}")

        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
                USING (tenant_id = current_setting('app.tenant_id', true)::uuid)
                WITH CHECK (tenant_id = current_setting('app.tenant_id', true)::uuid)
            """
        )

    # `tenants` is scoped by its own primary key rather than a tenant_id column.
    op.execute(f"GRANT SELECT ON tenants TO {APP_ROLE}")
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_self ON tenants
            USING (id = current_setting('app.tenant_id', true)::uuid)
        """
    )

    # Sequences are not used (UUID keys), but future ones should be reachable.
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE ON SEQUENCES TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_self ON tenants")
    op.execute("ALTER TABLE tenants DISABLE ROW LEVEL SECURITY")
    op.execute(f"REVOKE ALL ON tenants FROM {APP_ROLE}")

    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
        op.execute(f"REVOKE ALL ON {table} FROM {APP_ROLE}")

    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {APP_ROLE}")
    # The role itself is left in place: dropping a role that may own objects
    # elsewhere is exactly the kind of destructive side effect a downgrade
    # should not have.
