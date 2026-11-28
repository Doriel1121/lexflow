"""Per-firm AI data policy and PII redaction.

Policies (organizations.ai_processing_policy):
  allowed           text may be sent to external AI providers (zero-retention terms)
  redacted          identifiers are masked before any external provider sees the text
  self_hosted_only  only self-hosted providers (openai_compatible / ollama) may be
                    used; with an external provider the AI step is skipped

Redaction targets Israeli and generic identifiers: Israeli ID numbers (check-digit
validated), phone numbers, emails, IBANs, payment card numbers (Luhn validated)
and bank account numbers introduced by a keyword. Names and addresses are NOT
removed: they are what legal analysis is about.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Optional

logger = logging.getLogger(__name__)

SELF_HOSTED_PROVIDERS = {"openai_compatible", "ollama"}
VALID_POLICIES = {"allowed", "redacted", "self_hosted_only"}

_CACHE: dict[int, tuple[float, str]] = {}
_TTL = 60.0


class AIPolicyBlocked(Exception):
    """The firm's policy forbids sending this content to the routed provider."""

    reason = "ai_disabled_by_policy"


# ── Validators ────────────────────────────────────────────────────────────
def is_valid_israeli_id(value: str) -> bool:
    digits = re.sub(r"\D", "", value or "")
    if not digits or len(digits) > 9:
        return False
    digits = digits.zfill(9)
    if digits == "000000000":
        return False
    total = 0
    for i, ch in enumerate(digits):
        n = int(ch) * (1 if i % 2 == 0 else 2)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def luhn_ok(value: str) -> bool:
    digits = [int(c) for c in re.sub(r"\D", "", value)]
    if not 13 <= len(digits) <= 19:
        return False
    checksum = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        checksum += d
    return checksum % 10 == 0


# ── Redaction ─────────────────────────────────────────────────────────────
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_IBAN = re.compile(r"\bIL\d{2}(?:[ -]?\d{4}){4}[ -]?\d{3}\b", re.IGNORECASE)
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_PHONE = re.compile(
    r"(?<!\d)(?:\+972[ -]?|0)(?:5\d|[2-489]|7\d)[ -]?\d{3}[ -]?\d{4}(?!\d)"
)
_ID_CANDIDATE = re.compile(r"(?<!\d)\d{2,3}[ -]?\d{3}[ -]?\d{3,4}(?!\d)|(?<!\d)\d{9}(?!\d)")
_ACCOUNT = re.compile(
    r"((?:חשבון|ח-ן|ח\"ן|account)(?:\s*(?:מס(?:פר)?'?|no\.?|number|#))?\s*[:.]?\s*)(\d[\d -]{4,20}\d)",
    re.IGNORECASE,
)


def redact(text: str) -> str:
    if not text:
        return text
    out = _EMAIL.sub("[EMAIL]", text)
    out = _IBAN.sub("[IBAN]", out)
    out = _ACCOUNT.sub(lambda m: m.group(1) + "[ACCOUNT]", out)
    out = _CARD.sub(lambda m: "[CARD]" if luhn_ok(m.group(0)) else m.group(0), out)
    out = _PHONE.sub("[PHONE]", out)
    out = _ID_CANDIDATE.sub(lambda m: "[ID]" if is_valid_israeli_id(m.group(0)) else m.group(0), out)
    return out


# ── Policy lookup / enforcement ───────────────────────────────────────────
async def get_policy(organization_id: Optional[int]) -> str:
    if not organization_id:
        return "allowed"
    cached = _CACHE.get(organization_id)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    try:
        from sqlalchemy import select

        from app.db.models.organization import Organization
        from app.db.session import CeleryAsyncSessionLocal

        async with CeleryAsyncSessionLocal() as db:
            value = (
                await db.execute(select(Organization.ai_processing_policy).where(Organization.id == organization_id))
            ).scalar_one_or_none()
    except Exception as exc:  # fail closed to the safest *working* behaviour
        logger.warning("ai_policy_lookup_failed org=%s error=%s", organization_id, type(exc).__name__)
        value = "redacted"
    policy = value if value in VALID_POLICIES else "allowed"
    _CACHE[organization_id] = (time.monotonic() + _TTL, policy)
    return policy


def invalidate_policy_cache(organization_id: int) -> None:
    _CACHE.pop(organization_id, None)


def _provider_name(provider) -> str:
    return str(getattr(provider, "name", "") or "").lower()


async def prepare_text(organization_id: Optional[int], provider, text: str) -> str:
    """Apply the firm's policy to text bound for ``provider``; may raise AIPolicyBlocked."""
    policy = await get_policy(organization_id)
    name = _provider_name(provider)
    if name in SELF_HOSTED_PROVIDERS or policy == "allowed":
        return text
    if policy == "self_hosted_only":
        raise AIPolicyBlocked(f"policy self_hosted_only forbids provider '{name}'")
    return redact(text)


async def prepare_texts(organization_id: Optional[int], provider, texts: list[str]) -> list[str]:
    policy = await get_policy(organization_id)
    name = _provider_name(provider)
    if name in SELF_HOSTED_PROVIDERS or policy == "allowed":
        return texts
    if policy == "self_hosted_only":
        raise AIPolicyBlocked(f"policy self_hosted_only forbids provider '{name}'")
    return [redact(t) for t in texts]
