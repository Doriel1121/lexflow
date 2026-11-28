"""Password hashing and signed-token helpers.

Token types (the ``type`` claim) are never interchangeable:
  access          short-lived API bearer token
  refresh         long-lived, httpOnly cookie, carries a ``jti`` for rotation/revocation
  invite          organization invitation link
  password_reset  single-use password reset link (bound to the current password hash)
  ws              WebSocket connection ticket (60s)
  download        signed URL for streaming a stored file (local storage backend)
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from passlib.context import CryptContext

try:
    import bcrypt as _bcrypt
except Exception:  # pragma: no cover - optional legacy dependency
    _bcrypt = None

from app.core.config import settings

# ── Password hashing ──────────────────────────────────────────────────────
# New hashes: argon2id. Legacy hashes (pbkdf2_sha256 via passlib, bcrypt) still
# verify and are transparently upgraded on the next successful login.
# Tests use cheap parameters; real environments use argon2-cffi's RFC 9106 defaults.
_argon2 = PasswordHasher(time_cost=1, memory_cost=1024, parallelism=1) if settings.is_test else PasswordHasher()
_legacy_pbkdf2 = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")


def verify_password(plain_password: str, hashed_password: Optional[str]) -> bool:
    if not hashed_password or plain_password is None:
        return False
    try:
        if hashed_password.startswith("$argon2"):
            return _argon2.verify(hashed_password, plain_password)
        if hashed_password.startswith(("$2a$", "$2b$", "$2y$")):
            if _bcrypt is None:
                return False
            return _bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
        return _legacy_pbkdf2.verify(plain_password, hashed_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError, ValueError, TypeError):
        return False


def password_needs_rehash(hashed_password: Optional[str]) -> bool:
    if not hashed_password or not hashed_password.startswith("$argon2"):
        return True
    try:
        return _argon2.check_needs_rehash(hashed_password)
    except InvalidHashError:
        return True


def get_password_hash(password: str) -> str:
    return _argon2.hash(password)


COMMON_PASSWORDS = {
    "password", "password1", "password123", "123456789", "1234567890", "qwerty123",
    "qwertyuiop", "iloveyou1", "admin12345", "welcome123", "letmein123", "lexflow123",
}


def validate_password_strength(password: str) -> None:
    """Password policy for a legal/enterprise environment (NIST 800-63B style:
    length over composition rules, plus a small deny-list)."""
    min_length = settings.PASSWORD_MIN_LENGTH
    if password is None or len(password) < min_length:
        raise ValueError(f"Password must be at least {min_length} characters long.")
    if len(password) > 256:
        raise ValueError("Password must be at most 256 characters long.")
    if password.lower() in COMMON_PASSWORDS or len(set(password)) < 4:
        raise ValueError("Password is too common or too simple.")


# ── JWT helpers ───────────────────────────────────────────────────────────
ALGORITHM = settings.ALGORITHM
ACCESS_TOKEN_EXPIRE_MINUTES = settings.ACCESS_TOKEN_EXPIRE_MINUTES
REFRESH_TOKEN_EXPIRE_MINUTES = settings.REFRESH_TOKEN_EXPIRE_MINUTES

# Keep a module-level alias for callers that import it (signing key).
SECRET_KEY = settings.SECRET_KEY


class TokenError(Exception):
    """Raised when a token is missing, malformed, expired or of the wrong type."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _encode(payload: dict[str, Any], token_type: str, expires_delta: timedelta) -> str:
    to_encode = dict(payload)
    now = _now()
    to_encode.update({"type": token_type, "iat": now, "exp": now + expires_delta})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str, expected_type: str) -> dict[str, Any]:
    """Decode and validate a token of ``expected_type``; raise TokenError otherwise."""
    if not token:
        raise TokenError("missing token")
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError as exc:
        raise TokenError(str(exc)) from exc
    token_type = payload.get("type")
    # Tokens issued before the "type" claim existed are treated as access tokens.
    if token_type is None and expected_type == "access":
        return payload
    if token_type != expected_type:
        raise TokenError("wrong token type")
    return payload


def user_claims(user: Any) -> dict[str, Any]:
    role = getattr(user, "role", None)
    return {
        "email": user.email,
        "user_id": user.id,
        "org_id": user.organization_id,
        "role": role.value if hasattr(role, "value") else (str(role) if role else None),
    }


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    return _encode(data, "access", expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))


def create_refresh_token(
    data: dict,
    expires_delta: Optional[timedelta] = None,
    *,
    jti: Optional[str] = None,
    family: Optional[str] = None,
) -> str:
    payload = dict(data)
    payload["jti"] = jti or secrets.token_urlsafe(16)
    payload["fam"] = family or secrets.token_urlsafe(12)
    return _encode(payload, "refresh", expires_delta or timedelta(minutes=REFRESH_TOKEN_EXPIRE_MINUTES))


def decode_access_token(token: str) -> Optional[dict]:
    try:
        return decode_token(token, "access")
    except TokenError:
        return None


def create_invite_token(*, email: str, organization_id: int, role: str, invited_by: int) -> str:
    return _encode(
        {"email": email.lower(), "org_id": organization_id, "role": role, "invited_by": invited_by},
        "invite",
        timedelta(days=settings.INVITE_TOKEN_DAYS),
    )


def _password_fingerprint(hashed_password: Optional[str]) -> str:
    """Binds a reset token to the current password hash so it is single-use."""
    return hashlib.sha256((hashed_password or "").encode("utf-8")).hexdigest()[:16]


def create_password_reset_token(user: Any) -> str:
    return _encode(
        {"user_id": user.id, "pwf": _password_fingerprint(user.hashed_password)},
        "password_reset",
        timedelta(minutes=settings.PASSWORD_RESET_TOKEN_MINUTES),
    )


def password_reset_token_matches(payload: dict, user: Any) -> bool:
    return secrets.compare_digest(
        str(payload.get("pwf", "")), _password_fingerprint(user.hashed_password)
    )


def create_ws_ticket(user: Any) -> str:
    return _encode(
        {"user_id": user.id, "org_id": user.organization_id},
        "ws",
        timedelta(seconds=settings.WS_TICKET_TTL_SECONDS),
    )


def create_download_token(*, document_id: int, user_id: int, disposition: str) -> str:
    return _encode(
        {"doc": document_id, "uid": user_id, "disp": disposition},
        "download",
        timedelta(seconds=settings.SIGNED_URL_TTL_SECONDS),
    )



def create_mfa_token(user: Any) -> str:
    """Proof that the password step succeeded; useless without the second factor."""
    return _encode(
        {"user_id": user.id, "pwf": _password_fingerprint(user.hashed_password)},
        "mfa",
        timedelta(minutes=5),
    )


def mfa_token_matches(payload: dict, user: Any) -> bool:
    return secrets.compare_digest(str(payload.get("pwf", "")), _password_fingerprint(user.hashed_password))


def create_oauth_state(*, provider: str, mode: str, user_id: Optional[int] = None) -> tuple[str, str]:
    """Return (nonce, signed_state). The nonce travels as the OAuth ``state`` parameter;
    the signed state is kept in an httpOnly cookie and must match on callback."""
    nonce = secrets.token_urlsafe(24)
    token = _encode({"nonce": nonce, "provider": provider, "mode": mode, "uid": user_id}, "oauth_state", timedelta(minutes=10))
    return nonce, token
