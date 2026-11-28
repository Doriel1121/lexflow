"""Two-factor authentication: TOTP (RFC 6238 / RFC 4226) and recovery codes.

Standard-library implementation (HMAC-SHA1, 6 digits, 30-second steps) compatible
with Google Authenticator, Microsoft Authenticator, 1Password, Authy, etc.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from typing import Iterable, Optional
from urllib.parse import quote, urlencode

DIGITS = 6
STEP_SECONDS = 30
WINDOW = 1  # accept one step of clock drift either side
ISSUER = "LexFlow"


def generate_secret() -> str:
    """160-bit random secret, base32 without padding (RFC 4226 recommends >= 128 bits)."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _decode_secret(secret: str) -> bytes:
    padded = secret.upper() + "=" * (-len(secret) % 8)
    return base64.b32decode(padded)


def hotp(secret: str, counter: int) -> str:
    digest = hmac.new(_decode_secret(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**DIGITS)
    return str(code).zfill(DIGITS)


def current_step(at: Optional[float] = None) -> int:
    return int((time.time() if at is None else at) // STEP_SECONDS)


def verify_totp(secret: str, code: str, *, at: Optional[float] = None) -> Optional[int]:
    """Return the matched time step (for replay protection) or None."""
    code = (code or "").strip().replace(" ", "")
    if not secret or len(code) != DIGITS or not code.isdigit():
        return None
    step = current_step(at)
    for offset in range(-WINDOW, WINDOW + 1):
        candidate = step + offset
        if hmac.compare_digest(hotp(secret, candidate), code):
            return candidate
    return None


def provisioning_uri(secret: str, account_email: str) -> str:
    label = quote(f"{ISSUER}:{account_email}")
    params = urlencode({"secret": secret, "issuer": ISSUER, "algorithm": "SHA1", "digits": DIGITS, "period": STEP_SECONDS})
    return f"otpauth://totp/{label}?{params}"


def qr_svg(data: str) -> str:
    """Inline SVG QR code for the provisioning URI (rendered client-side as an <img>)."""
    try:
        import qrcode
        import qrcode.image.svg

        image = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
        return image.to_string(encoding="unicode")
    except Exception:  # pragma: no cover - optional dependency
        return ""


# ── Recovery codes ────────────────────────────────────────────────────────
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no ambiguous characters


def generate_recovery_codes(count: int = 10) -> list[str]:
    def one() -> str:
        raw = "".join(secrets.choice(_ALPHABET) for _ in range(8))
        return f"{raw[:4]}-{raw[4:]}"

    return [one() for _ in range(count)]


def normalize_recovery_code(code: str) -> str:
    cleaned = "".join(ch for ch in (code or "").lower() if ch.isalnum())
    return f"{cleaned[:4]}-{cleaned[4:]}" if len(cleaned) == 8 else ""


def hash_recovery_code(code: str) -> str:
    # ~40 bits of entropy each, single use, rate-limited: a keyed hash is sufficient.
    from app.core.config import settings

    return hmac.new(settings.SECRET_KEY.encode(), normalize_recovery_code(code).encode(), hashlib.sha256).hexdigest()


def consume_recovery_code(stored_hashes: Optional[Iterable[str]], code: str) -> Optional[list[str]]:
    """Return the remaining hashes if ``code`` matched one (it is removed), else None."""
    normalized = normalize_recovery_code(code)
    if not normalized:
        return None
    target = hash_recovery_code(normalized)
    remaining = list(stored_hashes or [])
    for stored in remaining:
        if hmac.compare_digest(stored, target):
            remaining.remove(stored)
            return remaining
    return None
