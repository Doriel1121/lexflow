"""Two-factor authentication endpoints (mounted under /v1/auth)."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mfa
from app.core.dependencies import get_current_active_user, get_db, org_requires_mfa
from app.core.rate_limit import enforce_rate_limit, record_login_failure
from app.core.redis_client import kv
from app.core.security import TokenError, decode_token, mfa_token_matches, verify_password
from app.db.models.user import User as DBUser
from app.services.audit import log_audit

router = APIRouter()


class MFAVerify(BaseModel):
    mfa_token: str = Field(min_length=10, max_length=4096)
    code: str = Field(min_length=6, max_length=20)


class MFACode(BaseModel):
    code: str = Field(min_length=6, max_length=20)


class MFADisable(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    code: str = Field(min_length=6, max_length=20)


async def _check_second_factor(db: AsyncSession, user: DBUser, code: str) -> str:
    """Validate a TOTP or recovery code. Returns the method used; raises 400 otherwise.
    TOTP codes are single-use (replay-protected per time step)."""
    code = (code or "").strip()
    if code.replace(" ", "").isdigit():
        step = mfa.verify_totp(user.mfa_secret or "", code)
        if step is not None:
            try:
                store = await kv()
                fresh = await store.set(f"mfa:used:{user.id}:{step}", "1", ex=mfa.STEP_SECONDS * 4, nx=True)
            except Exception:
                fresh = True
            if fresh:
                return "totp"
    else:
        remaining = mfa.consume_recovery_code(user.mfa_recovery_codes, code)
        if remaining is not None:
            user.mfa_recovery_codes = remaining
            db.add(user)
            await db.commit()
            return "recovery_code"
    # 422 (not 400): clients treat 400 on /mfa/verify as "sign-in expired, start over".
    raise HTTPException(status_code=422, detail="Invalid verification code.")


@router.post("/mfa/verify")
async def verify_mfa_login(body: MFAVerify, response: Response, db: AsyncSession = Depends(get_db)):
    """Second step of login: exchange the mfa_token + a code for a session."""
    from app.api.v1.endpoints.auth import _issue_session

    invalid = HTTPException(status_code=400, detail="Your sign-in attempt expired. Please sign in again.")
    try:
        payload = decode_token(body.mfa_token, "mfa")
    except TokenError:
        raise invalid
    user = await db.get(DBUser, int(payload.get("user_id") or 0))
    if not user or not user.is_active or not user.mfa_enabled or not mfa_token_matches(payload, user):
        raise invalid

    await enforce_rate_limit("mfa-verify", str(user.id), limit=5, window_seconds=60)
    try:
        method = await _check_second_factor(db, user, body.code)
    except HTTPException:
        await record_login_failure(user.email)
        raise
    session = await _issue_session(db, response, user)
    await log_audit(
        db,
        event_type="mfa_login",
        organization_id=user.organization_id,
        user_id=user.id,
        resource_type="user",
        resource_id=str(user.id),
        metadata_json={"method": method},
    )
    return session


@router.get("/mfa/status")
async def mfa_status(db: AsyncSession = Depends(get_db), current_user: DBUser = Depends(get_current_active_user)):
    required = bool(current_user.organization_id) and await org_requires_mfa(db, current_user.organization_id)
    return {
        "enabled": bool(current_user.mfa_enabled),
        "required_by_org": required,
        "recovery_codes_remaining": len(current_user.mfa_recovery_codes or []),
    }


@router.post("/mfa/setup")
async def mfa_setup(db: AsyncSession = Depends(get_db), current_user: DBUser = Depends(get_current_active_user)):
    """Start enrollment: a new pending secret, shown once as a QR code + text."""
    if current_user.mfa_enabled:
        raise HTTPException(status_code=400, detail="Two-factor authentication is already enabled.")
    secret = mfa.generate_secret()
    current_user.mfa_pending_secret = secret
    db.add(current_user)
    await db.commit()
    uri = mfa.provisioning_uri(secret, current_user.email)
    return {"secret": secret, "otpauth_uri": uri, "qr_svg": mfa.qr_svg(uri)}


@router.post("/mfa/enable")
async def mfa_enable(
    body: MFACode,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(get_current_active_user),
):
    await enforce_rate_limit("mfa-enable", str(current_user.id), limit=10, window_seconds=300)
    secret = current_user.mfa_pending_secret
    if not secret or mfa.verify_totp(secret, body.code) is None:
        raise HTTPException(status_code=422, detail="Invalid verification code.")
    codes = mfa.generate_recovery_codes()
    current_user.mfa_secret = secret
    current_user.mfa_pending_secret = None
    current_user.mfa_enabled = True
    current_user.mfa_enabled_at = datetime.utcnow()
    current_user.mfa_recovery_codes = [mfa.hash_recovery_code(c) for c in codes]
    db.add(current_user)
    await db.commit()
    await log_audit(
        db,
        event_type="mfa_enabled",
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        resource_type="user",
        resource_id=str(current_user.id),
    )
    return {"recovery_codes": codes}


@router.post("/mfa/disable")
async def mfa_disable(
    body: MFADisable,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(get_current_active_user),
):
    if current_user.organization_id and await org_requires_mfa(db, current_user.organization_id):
        raise HTTPException(status_code=400, detail="Your organization requires two-factor authentication.")
    await enforce_rate_limit("mfa-disable", str(current_user.id), limit=5, window_seconds=300)
    if not verify_password(body.password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    if not current_user.mfa_enabled:
        return {"enabled": False}
    await _check_second_factor(db, current_user, body.code)
    current_user.mfa_enabled = False
    current_user.mfa_secret = None
    current_user.mfa_recovery_codes = None
    db.add(current_user)
    await db.commit()
    await log_audit(
        db,
        event_type="mfa_disabled",
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        resource_type="user",
        resource_id=str(current_user.id),
    )
    return {"enabled": False}


@router.post("/mfa/recovery-codes")
async def mfa_regenerate_codes(
    body: MFACode,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(get_current_active_user),
):
    if not current_user.mfa_enabled:
        raise HTTPException(status_code=400, detail="Two-factor authentication is not enabled.")
    await enforce_rate_limit("mfa-codes", str(current_user.id), limit=5, window_seconds=300)
    await _check_second_factor(db, current_user, body.code)
    codes = mfa.generate_recovery_codes()
    current_user.mfa_recovery_codes = [mfa.hash_recovery_code(c) for c in codes]
    db.add(current_user)
    await db.commit()
    return {"recovery_codes": codes}
