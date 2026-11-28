"""Database engines and session factories.

API processes use a connection pool (pre-ping + recycle so dropped connections
from managed Postgres/PgBouncer are replaced transparently). Celery workers run
each task in a fresh event loop (``asyncio.run``), and asyncpg connections cannot
cross loops, so in worker processes every engine uses NullPool. Put PgBouncer
(transaction mode) in front of Postgres in production to keep that cheap.
"""
import os
from typing import AsyncGenerator

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.db.base import Base  # noqa: F401  (re-exported for callers)

DATABASE_URL = settings.DATABASE_URL

_server_settings = {"application_name": f"lexflow-{os.getenv('LEXFLOW_PROCESS_MODE', 'api')}"}
if settings.DB_STATEMENT_TIMEOUT_MS > 0 and not settings.DB_PGBOUNCER:
    # PgBouncer (transaction mode) rejects this startup parameter: set it on the DB role instead
    # (ALTER ROLE lexflow SET statement_timeout = '60s').
    _server_settings["statement_timeout"] = str(int(settings.DB_STATEMENT_TIMEOUT_MS))

_connect_args: dict = {"server_settings": _server_settings}
if settings.DB_PGBOUNCER:
    # asyncpg prepared-statement caching is incompatible with transaction pooling.
    _connect_args["statement_cache_size"] = 0
    _connect_args["prepared_statement_cache_size"] = 0
if settings.db_ssl_required:
    _connect_args["ssl"] = "require"

# Set by app/core/celery.py before the app is imported in worker processes.
IS_WORKER_PROCESS = os.getenv("LEXFLOW_DB_NULLPOOL", "").lower() in {"1", "true", "yes"}

if IS_WORKER_PROCESS:
    engine = create_async_engine(DATABASE_URL, poolclass=NullPool, echo=False, connect_args=_connect_args)
else:
    engine = create_async_engine(
        DATABASE_URL,
        echo=False,
        pool_size=max(1, settings.DB_POOL_SIZE),
        max_overflow=max(0, settings.DB_MAX_OVERFLOW),
        pool_pre_ping=True,
        pool_recycle=max(60, settings.DB_POOL_RECYCLE_SECONDS),
        pool_timeout=30,
        connect_args=_connect_args,
    )

AsyncSessionLocal = async_sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# Dedicated NullPool engine for Celery tasks (kept for existing imports).
celery_engine = engine if IS_WORKER_PROCESS else create_async_engine(
    DATABASE_URL, poolclass=NullPool, echo=False, connect_args=_connect_args
)

CeleryAsyncSessionLocal = async_sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=celery_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


# ── Tenant context for row-level security (app/db/rls.py) ────────────────
_SET_ORG = text("SELECT set_config('app.org_id', :org_id, true)")


@event.listens_for(Session, "after_begin")
def _apply_tenant_context(session, transaction, connection) -> None:
    """Every transaction of a tenant-scoped session re-applies ``app.org_id``
    (transaction-local, so pooled connections never leak a previous tenant)."""
    org_id = session.info.get("org_id")
    if org_id and settings.DB_RLS_CONTEXT:
        connection.execute(_SET_ORG, {"org_id": str(int(org_id))})


async def bind_tenant(session: AsyncSession, organization_id: int) -> None:
    """Scope ``session`` to one organization for the rest of the request."""
    if not settings.DB_RLS_CONTEXT:
        return
    session.info["org_id"] = int(organization_id)
    if session.in_transaction():
        await session.execute(_SET_ORG, {"org_id": str(int(organization_id))})


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
