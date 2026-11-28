#!/usr/bin/env python3
"""Run Alembic migrations safely as a release step.

* Never drops data. If the database has tables but no Alembic tracking, the
  script refuses to continue and asks an operator to reconcile (e.g. stamp the
  correct revision after verifying the schema) instead of guessing.
* Holds a Postgres advisory lock for the duration, so concurrent deploys or
  replicas can never run migrations at the same time.
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import create_engine, inspect, text  # noqa: E402

from app.core.config import settings  # noqa: E402

MIGRATION_LOCK_ID = 74_110_001  # arbitrary bigint for pg_advisory_lock


def get_sync_url(async_url: str) -> str:
    return async_url.replace("postgresql+asyncpg://", "postgresql://")


def main() -> int:
    if not settings.DATABASE_URL:
        print("ERROR: DATABASE_URL is not set")
        return 1

    engine = create_engine(get_sync_url(settings.DATABASE_URL), pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            print("Acquiring migration lock...")
            conn.execute(text("SELECT pg_advisory_lock(:id)"), {"id": MIGRATION_LOCK_ID})
            try:
                tables = inspect(conn).get_table_names()
                if tables and "alembic_version" not in tables:
                    print(
                        "ERROR: the database has tables but no alembic_version table.\n"
                        "Refusing to migrate automatically. Verify the schema, then run\n"
                        "  alembic stamp <revision>\n"
                        "for the revision that matches it, and re-run this script."
                    )
                    return 2
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                conn.commit()

                print("Running alembic upgrade head...")
                result = subprocess.run(["alembic", "upgrade", "head"], cwd=Path(__file__).parent.parent)
                if result.returncode != 0:
                    print("ERROR: migration failed")
                    return result.returncode
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": MIGRATION_LOCK_ID})
                conn.commit()
    finally:
        engine.dispose()

    print("Migration completed successfully")
    return 0


if __name__ == "__main__":
    sys.exit(main())
