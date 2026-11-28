"""pgvector query tuning for tenant-filtered nearest-neighbour search.

With one HNSW index shared by all firms, a filtered query (organization_id = X)
post-filters the index candidates; for small firms that can leave few or no
results. pgvector >= 0.8 supports iterative index scans, which keep scanning
until enough rows pass the filter. ``ef_search`` raises recall for top-k.
"""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_PGVECTOR_VERSION: Optional[tuple[int, ...]] = None


async def _pgvector_version(db: AsyncSession) -> tuple[int, ...]:
    global _PGVECTOR_VERSION
    if _PGVECTOR_VERSION is None:
        try:
            raw = (await db.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'"))).scalar()
            _PGVECTOR_VERSION = tuple(int(p) for p in str(raw or "0").split(".")[:3] if p.isdigit())
        except Exception:
            _PGVECTOR_VERSION = (0,)
    return _PGVECTOR_VERSION


async def tune_vector_search(db: AsyncSession, *, ef_search: int = 100) -> None:
    """Apply transaction-local HNSW settings before a vector query (best effort)."""
    try:
        version = await _pgvector_version(db)
        if version >= (0, 5):
            await db.execute(text(f"SET LOCAL hnsw.ef_search = {int(ef_search)}"))
        if version >= (0, 8):
            await db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    except Exception as exc:
        logger.debug("vector search tuning skipped: %s", type(exc).__name__)
