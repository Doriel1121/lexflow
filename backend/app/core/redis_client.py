"""Shared async Redis client with an in-process fallback.

Production uses Redis so rate limits, token revocation and locks are shared by
every API replica and worker. In development/test, or when Redis is briefly
unreachable, a small in-memory store keeps the app functional (per-process only).
"""
from __future__ import annotations

import logging
import time
from typing import Optional

from app.core.config import settings

logger = logging.getLogger(__name__)

_client = None


class InMemoryKV:
    """Minimal subset of Redis commands used by the app (per-process only)."""

    def __init__(self) -> None:
        self._data: dict[str, tuple[str, Optional[float]]] = {}

    def _get_live(self, key: str) -> Optional[str]:
        item = self._data.get(key)
        if not item:
            return None
        value, expires_at = item
        if expires_at is not None and expires_at <= time.monotonic():
            self._data.pop(key, None)
            return None
        return value

    async def get(self, key: str) -> Optional[str]:
        return self._get_live(key)

    async def set(self, key: str, value, ex: Optional[int] = None, nx: bool = False) -> bool:
        if nx and self._get_live(key) is not None:
            return False
        expires_at = time.monotonic() + ex if ex else None
        self._data[key] = (str(value), expires_at)
        return True

    async def delete(self, *keys: str) -> int:
        removed = 0
        for key in keys:
            if self._data.pop(key, None) is not None:
                removed += 1
        return removed

    async def incr(self, key: str) -> int:
        current = self._get_live(key)
        expires_at = self._data.get(key, (None, None))[1] if current is not None else None
        value = int(current or 0) + 1
        self._data[key] = (str(value), expires_at)
        return value

    async def expire(self, key: str, seconds: int) -> bool:
        current = self._get_live(key)
        if current is None:
            return False
        self._data[key] = (current, time.monotonic() + seconds)
        return True

    async def ttl(self, key: str) -> int:
        item = self._data.get(key)
        if not item or self._get_live(key) is None:
            return -2
        expires_at = item[1]
        if expires_at is None:
            return -1
        return max(0, int(expires_at - time.monotonic()))

    def clear(self) -> None:
        self._data.clear()


memory_kv = InMemoryKV()


def _use_memory_only() -> bool:
    return settings.is_test


async def get_redis():
    """Return a connected async Redis client, or ``None`` if unavailable."""
    global _client
    if _use_memory_only():
        return None
    if _client is not None:
        return _client
    try:
        import redis.asyncio as redis

        _client = redis.from_url(
            settings.REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
            health_check_interval=30,
        )
        return _client
    except Exception as exc:  # pragma: no cover - import/config failure
        logger.warning("Redis client unavailable: %s", type(exc).__name__)
        return None


async def kv():
    """Return a Redis-like store: Redis when reachable, else the in-memory fallback."""
    client = await get_redis()
    return client if client is not None else memory_kv


async def close_redis() -> None:
    global _client
    if _client is not None:
        try:
            await _client.aclose()
        except Exception:
            pass
        _client = None
