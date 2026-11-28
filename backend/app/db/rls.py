"""Postgres row-level security (defense in depth for tenant isolation).

When a request runs in a tenant context, the session sets the transaction-local
setting ``app.org_id`` (see ``app/db/session.py``). The policies below then make
rows of other organizations invisible and unwritable — even if application code
forgets a WHERE clause. Without a tenant context (Celery workers, migrations,
the public email webhook, platform-admin aggregates) the setting is empty and the
policies don't restrict, so trusted background code keeps working.

``FORCE ROW LEVEL SECURITY`` makes the policies apply to the table owner too,
so this works even when the app connects as the owning role.
"""

RLS_TABLES = (
    "documents",
    "document_chunks",
    "cases",
    "case_notes",
    "clients",
    "deadlines",
    "summaries",
    "notifications",
    "email_configs",
    "connector_tokens",
    "court_case_links",
    "court_documents",
)
# Tags: organization_id IS NULL rows are shared system tags readable by everyone.
RLS_TABLES_WITH_GLOBAL_ROWS = ("tags",)

_CTX = "coalesce(current_setting('app.org_id', true), '')"


def _predicate(allow_global: bool) -> str:
    # NULLIF, not a plain cast: Postgres may evaluate both OR branches, and ''::integer
    # would raise for every query that runs without a tenant context.
    base = f"({_CTX} = '' OR organization_id = NULLIF({_CTX}, '')::integer"
    if allow_global:
        base += " OR organization_id IS NULL"
    return base + ")"


def enable_statements() -> list[str]:
    statements: list[str] = []
    for table, allow_global in [(t, False) for t in RLS_TABLES] + [(t, True) for t in RLS_TABLES_WITH_GLOBAL_ROWS]:
        predicate = _predicate(allow_global)
        statements += [
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY",
            f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
            f"DROP POLICY IF EXISTS tenant_isolation ON {table}",
            f"CREATE POLICY tenant_isolation ON {table} USING {predicate} WITH CHECK {predicate}",
        ]
    return statements


def disable_statements() -> list[str]:
    statements: list[str] = []
    for table in RLS_TABLES + RLS_TABLES_WITH_GLOBAL_ROWS:
        statements += [
            f"DROP POLICY IF EXISTS tenant_isolation ON {table}",
            f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY",
            f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY",
        ]
    return statements
