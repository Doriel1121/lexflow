"""Refresh-token rotation and revocation.

Each login starts a token *family*. Redis stores the family's current ``jti``.
Refreshing rotates the jti; presenting an older jti from the same family means
the token was stolen and replayed, so the whole family is revoked (OWASP refresh
token rotation). Logout deletes the family.

If Redis is unreachable we fail open to stateless validation (logged) so a cache
outage does not log every user out.
"""
from __future__ import annotations

import logging
import secrets

from app.core.config import settings
from app.core.redis_client import kv

logger = logging.getLogger(__name__)


def _family_key(family: str) -> str:
    return f"rtfam:{family}"


def _ttl_seconds() -> int:
    return int(settings.REFRESH_TOKEN_EXPIRE_MINUTES) * 60


async def start_family(family: str, jti: str) -> None:
    try:
        store = await kv()
        await store.set(_family_key(family), jti, ex=_ttl_seconds())
    except Exception as exc:
        logger.warning("token_store_unavailable op=start error=%s", type(exc).__name__)


class RefreshReuseDetected(Exception):
    pass


class RefreshRevoked(Exception):
    pass


def _previous_key(family: str) -> str:
    return f"rtprev:{family}"


async def rotate(family: str, presented_jti: str) -> str:
    """Validate ``presented_jti`` for ``family`` and return the new jti.

    The token that was current until a few seconds ago is still accepted during a short
    grace window (REFRESH_REUSE_GRACE_SECONDS) — two tabs refreshing at the same moment
    is not theft. Anything older is treated as replay and revokes the whole family.
    """
    new_jti = secrets.token_urlsafe(16)
    grace = max(0, int(getattr(settings, "REFRESH_REUSE_GRACE_SECONDS", 20)))
    try:
        store = await kv()
        current = await store.get(_family_key(family))
        if current is None:
            raise RefreshRevoked()
        if not secrets.compare_digest(str(current), str(presented_jti)):
            previous = await store.get(_previous_key(family)) if grace else None
            if previous is None or not secrets.compare_digest(str(previous), str(presented_jti)):
                await store.delete(_family_key(family), _previous_key(family))
                raise RefreshReuseDetected()
        if grace:
            await store.set(_previous_key(family), str(current), ex=grace)
        await store.set(_family_key(family), new_jti, ex=_ttl_seconds())
    except (RefreshRevoked, RefreshReuseDetected):
        raise
    except Exception as exc:
        logger.warning("token_store_unavailable op=rotate error=%s", type(exc).__name__)
    return new_jti


async def revoke_family(family: str) -> None:
    if not family:
        return
    try:
        store = await kv()
        await store.delete(_family_key(family), _previous_key(family))
    except Exception as exc:
        logger.warning("token_store_unavailable op=revoke error=%s", type(exc).__name__)
