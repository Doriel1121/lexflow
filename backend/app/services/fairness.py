"""Per-firm fairness for document processing.

Each firm may have at most ``ORG_MAX_CONCURRENT_DOCUMENTS`` documents in the
pipeline at once. Slots are leases in a Redis sorted set (member = run id,
score = expiry), so a worker that dies never leaks a slot permanently. When a
firm is at its cap the task is re-queued with a short delay instead of occupying
a worker, letting other firms' documents through.
"""
from __future__ import annotations

import logging
import os
import time

from app.core.config import settings

logger = logging.getLogger(__name__)

_ACQUIRE_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local expires = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, '-inf', now)
if redis.call('ZSCORE', key, member) then
  redis.call('ZADD', key, expires, member)
  return 1
end
if redis.call('ZCARD', key) < limit then
  redis.call('ZADD', key, expires, member)
  redis.call('EXPIRE', key, math.ceil(expires - now) + 60)
  return 1
end
return 0
"""


def _key(organization_id: int) -> str:
    return f"docslots:{organization_id}"


def _lease_seconds() -> int:
    return int(os.getenv("CELERY_TASK_TIME_LIMIT", "3600")) + 300


def _sync_client():
    from app.api.ws.notifications import _get_sync_redis

    return _get_sync_redis()


def acquire_slot(organization_id: int | None, run_id: str) -> bool:
    """True if the run may proceed now. Fails open when Redis is unavailable."""
    limit = int(settings.ORG_MAX_CONCURRENT_DOCUMENTS or 0)
    if not organization_id or limit <= 0 or settings.is_test:
        return True
    now = time.time()
    try:
        allowed = _sync_client().eval(_ACQUIRE_LUA, 1, _key(organization_id), now, now + _lease_seconds(), limit, run_id)
        return bool(allowed)
    except Exception as exc:
        logger.warning("fairness_unavailable org=%s error=%s", organization_id, type(exc).__name__)
        return True


def release_slot(organization_id: int | None, run_id: str) -> None:
    if not organization_id or settings.is_test:
        return
    try:
        _sync_client().zrem(_key(organization_id), run_id)
    except Exception:
        pass


async def backlog_size(db, organization_id: int) -> int:
    from sqlalchemy import func, select

    from app.db.models.document import Document, DocumentProcessingStatus

    return int(
        (
            await db.execute(
                select(func.count(Document.id)).where(
                    Document.organization_id == organization_id,
                    Document.processing_status.in_([DocumentProcessingStatus.PENDING, DocumentProcessingStatus.PROCESSING]),
                )
            )
        ).scalar()
        or 0
    )
