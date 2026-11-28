"""Fixed-window rate limiting and login lockout, shared across processes via Redis.

Falls back to a per-process in-memory store when Redis is unreachable so a
Redis blip degrades protection instead of taking the API down.
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import HTTPException, Request, status

from app.core.config import settings
from app.core.redis_client import kv, memory_kv

logger = logging.getLogger(__name__)


async def _incr_window(key: str, window_seconds: int) -> tuple[int, int]:
    """Increment ``key`` inside a fixed window; return (count, seconds_until_reset)."""
    try:
        store = await kv()
        count = await store.incr(key)
        if count == 1:
            await store.expire(key, window_seconds)
        ttl = await store.ttl(key)
        if ttl is None or ttl < 0:
            await store.expire(key, window_seconds)
            ttl = window_seconds
        return int(count), int(ttl)
    except Exception as exc:
        logger.warning("rate_limit_store_error key_prefix=%s error=%s", key.split(":", 2)[:2], type(exc).__name__)
        count = await memory_kv.incr(key)
        if count == 1:
            await memory_kv.expire(key, window_seconds)
        return int(count), max(1, await memory_kv.ttl(key))


def _too_many(retry_after: int, detail: str = "Too many attempts. Please wait and try again.") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=detail,
        headers={"Retry-After": str(max(1, int(retry_after)))},
    )


async def enforce_rate_limit(scope: str, identifier: str, *, limit: int, window_seconds: int) -> None:
    """Raise 429 (with Retry-After) once ``identifier`` exceeds ``limit`` per window."""
    if limit <= 0 or not identifier:
        return
    count, ttl = await _incr_window(f"rl:{scope}:{identifier}", window_seconds)
    if count > limit:
        raise _too_many(ttl)


def client_ip(request: Request) -> str:
    """Client IP as resolved by uvicorn's proxy-headers handling (FORWARDED_ALLOW_IPS)."""
    return (request.client.host if request.client else None) or "unknown"


# ── Login protection ──────────────────────────────────────────────────────
def _lock_key(account: str) -> str:
    return f"lock:login:{account}"


def _fail_key(account: str) -> str:
    return f"fail:login:{account}"


async def enforce_login_rate_limit(request: Request, account: str) -> None:
    """Per-IP and per-account throttling plus lockout check, before verifying a password."""
    account = (account or "").strip().lower()
    ip = client_ip(request)
    # Per-IP limit is generous (shared NAT in law offices); per-account limit is the real guard.
    await enforce_rate_limit("login-ip", ip, limit=max(settings.RATE_LIMIT_LOGIN_PER_MINUTE * 5, 50), window_seconds=60)
    await enforce_rate_limit("login-acct", account, limit=settings.RATE_LIMIT_LOGIN_PER_MINUTE, window_seconds=60)
    try:
        store = await kv()
        ttl = await store.ttl(_lock_key(account))
    except Exception:
        ttl = await memory_kv.ttl(_lock_key(account))
    if ttl and ttl > 0:
        raise _too_many(ttl, "Account temporarily locked after repeated failed sign-ins. Try again later.")


async def record_login_failure(account: str) -> None:
    account = (account or "").strip().lower()
    if not account:
        return
    window = settings.LOGIN_LOCKOUT_MINUTES * 60
    count, _ = await _incr_window(_fail_key(account), window)
    if count >= settings.LOGIN_LOCKOUT_THRESHOLD:
        try:
            store = await kv()
            await store.set(_lock_key(account), "1", ex=window)
            await store.delete(_fail_key(account))
        except Exception:
            await memory_kv.set(_lock_key(account), "1", ex=window)
        logger.warning("login_lockout account_hash=%s", hash(account) & 0xFFFFFFFF)


async def clear_login_failures(account: str) -> None:
    account = (account or "").strip().lower()
    try:
        store = await kv()
        await store.delete(_fail_key(account))
    except Exception:
        await memory_kv.delete(_fail_key(account))


async def enforce_simple_limit(request: Request, scope: str, *, limit: int, window_seconds: int, identifier: Optional[str] = None) -> None:
    await enforce_rate_limit(scope, identifier or client_ip(request), limit=limit, window_seconds=window_seconds)
