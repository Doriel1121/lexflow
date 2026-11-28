"""Authentication: registration, password login, OAuth, refresh rotation, logout,
password reset/change, and the development-only login."""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_active_user, get_db
from app.core.rate_limit import (
    clear_login_failures,
    enforce_login_rate_limit,
    enforce_simple_limit,
    record_login_failure,
)
from app.core.security import (
    TokenError,
    create_access_token,
    create_password_reset_token,
    create_refresh_token,
    decode_token,
    get_password_hash,
    password_needs_rehash,
    password_reset_token_matches,
    user_claims,
    validate_password_strength,
    verify_password,
)
from app.core import token_store
from app.crud.organization import organization_crud
from app.crud.user import normalize_email, user_crud
from app.db.models.user import User as DBUser, UserRole
from app.schemas.organization import OrganizationCreate
from app.services import mailer

logger = logging.getLogger(__name__)
router = APIRouter()

REFRESH_COOKIE = "refresh_token"
REFRESH_COOKIE_PATH = "/v1/auth"
OAUTH_STATE_COOKIE = "oauth_state"


class UserRegister(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    full_name: str = Field(min_length=1, max_length=200)
    organization_name: str = Field(min_length=1, max_length=200)
    accept_terms: bool = False


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=10, max_length=4096)
    new_password: str = Field(min_length=1, max_length=256)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


# ── Session helpers ───────────────────────────────────────────────────────
def _cookie_kwargs() -> dict:
    samesite = (settings.COOKIE_SAMESITE or "").lower()
    if samesite not in {"lax", "strict", "none"}:
        samesite = "lax" if settings.is_development or settings.is_test else "none"
    kwargs = {
        "httponly": True,
        "secure": not (settings.is_development or settings.is_test),
        "samesite": samesite,
        "path": REFRESH_COOKIE_PATH,
    }
    if settings.COOKIE_DOMAIN:
        kwargs["domain"] = settings.COOKIE_DOMAIN
    return kwargs


def _set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=token,
        max_age=int(settings.REFRESH_TOKEN_EXPIRE_MINUTES) * 60,
        **_cookie_kwargs(),
    )


def _clear_refresh_cookie(response: Response) -> None:
    kwargs = _cookie_kwargs()
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH, domain=kwargs.get("domain"))
    # Older builds set the cookie on "/"; clear that too.
    response.delete_cookie(REFRESH_COOKIE, path="/", domain=kwargs.get("domain"))


def _user_payload(user: DBUser) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role.value if hasattr(user.role, "value") else user.role,
    }


async def _issue_session(db: AsyncSession, response: Response, user: DBUser) -> dict:
    """Create an access token + a new refresh-token family and set the cookie."""
    claims = user_claims(user)
    access = create_access_token(claims, timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    family = secrets.token_urlsafe(12)
    jti = secrets.token_urlsafe(16)
    refresh = create_refresh_token(claims, timedelta(minutes=settings.REFRESH_TOKEN_EXPIRE_MINUTES), jti=jti, family=family)
    await token_store.start_family(family, jti)
    _set_refresh_cookie(response, refresh)

    user.last_login_at = datetime.utcnow()
    db.add(user)
    await db.commit()
    return {"access_token": access, "token_type": "bearer", "user": _user_payload(user)}


# ── Registration / login ──────────────────────────────────────────────────
@router.post("/register")
async def register(user_in: UserRegister, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    """Register a new organization and its first org-admin user."""
    await enforce_simple_limit(request, "register", limit=settings.RATE_LIMIT_REGISTER_PER_HOUR, window_seconds=3600)

    if not user_in.accept_terms:
        raise HTTPException(status_code=400, detail="You must accept the Terms of Service and Privacy Policy.")
    try:
        validate_password_strength(user_in.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    email = normalize_email(user_in.email)
    if await user_crud.get_by_email(db, email=email):
        raise HTTPException(status_code=400, detail="A user with this email already exists.")

    # Organization + user in one transaction so a failure never leaves an orphan org.
    try:
        org = await organization_crud.create(db, OrganizationCreate(name=user_in.organization_name.strip()), commit=False)
        user = DBUser(
            email=email,
            hashed_password=get_password_hash(user_in.password),
            full_name=user_in.full_name.strip(),
            is_active=True,
            is_superuser=False,
            role=UserRole.ORG_ADMIN,
            organization_id=org.id,
            terms_accepted_at=datetime.utcnow(),
            terms_version=settings.TERMS_VERSION,
            password_changed_at=datetime.utcnow(),
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="A user with this email already exists.")

    return await _issue_session(db, response, user)


@router.post("/login")
async def login_native(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    form_data: OAuth2PasswordRequestForm = Depends(),
):
    """OAuth2-compatible password login."""
    account = normalize_email(form_data.username)
    await enforce_login_rate_limit(request, account)

    user = await user_crud.get_by_email(db, email=account)
    if not user or not verify_password(form_data.password, user.hashed_password):
        await record_login_failure(account)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account is deactivated")

    await clear_login_failures(account)
    if password_needs_rehash(user.hashed_password):
        user.hashed_password = get_password_hash(form_data.password)
    if user.role is None:
        user.role = UserRole.LAWYER

    if user.mfa_enabled:
        # Password was right; a second factor is still required before any session exists.
        await db.commit()  # persist a hash upgrade, if any
        return mfa_challenge(user)
    return await _issue_session(db, response, user)


def mfa_challenge(user: DBUser) -> dict:
    from app.core.security import create_mfa_token

    return {"mfa_required": True, "mfa_token": create_mfa_token(user), "methods": ["totp", "recovery_code"]}


# ── Refresh / logout ──────────────────────────────────────────────────────
@router.post("/refresh")
async def refresh_token(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    """Exchange the refresh cookie for a new access token and rotate the refresh token."""
    raw = request.cookies.get(REFRESH_COOKIE)
    unauthorized = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired")
    if not raw:
        raise unauthorized
    try:
        payload = decode_token(raw, "refresh")
    except TokenError:
        _clear_refresh_cookie(response)
        raise unauthorized

    user = await user_crud.get(db, payload.get("user_id")) if payload.get("user_id") else None
    if not user or not user.is_active:
        _clear_refresh_cookie(response)
        raise unauthorized
    # Tokens issued before a password change are invalid.
    issued_at = payload.get("iat")
    if issued_at and user.password_changed_at and datetime.utcfromtimestamp(int(issued_at)) < user.password_changed_at - timedelta(seconds=5):
        raise unauthorized

    family = payload.get("fam")
    jti = payload.get("jti")
    if family and jti:
        try:
            new_jti = await token_store.rotate(family, jti)
        except token_store.RefreshReuseDetected:
            logger.warning("refresh_token_reuse_detected user_id=%s", user.id)
            _clear_refresh_cookie(response)
            raise unauthorized
        except token_store.RefreshRevoked:
            _clear_refresh_cookie(response)
            raise unauthorized
    else:
        # Legacy refresh token (pre-rotation): migrate it into a family once.
        family = secrets.token_urlsafe(12)
        new_jti = secrets.token_urlsafe(16)
        await token_store.start_family(family, new_jti)

    claims = user_claims(user)
    remaining = None
    if payload.get("exp"):
        remaining = datetime.utcfromtimestamp(int(payload["exp"])) - datetime.utcnow()
    refresh_ttl = remaining if remaining and remaining.total_seconds() > 60 else timedelta(minutes=settings.REFRESH_TOKEN_EXPIRE_MINUTES)
    _set_refresh_cookie(response, create_refresh_token(claims, refresh_ttl, jti=new_jti, family=family))
    access = create_access_token(claims, timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    return {"access_token": access, "token_type": "bearer"}


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request):
    raw = request.cookies.get(REFRESH_COOKIE)
    if raw:
        try:
            payload = decode_token(raw, "refresh")
            await token_store.revoke_family(payload.get("fam") or "")
        except TokenError:
            pass
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_refresh_cookie(response)
    return response


# ── Password reset / change ───────────────────────────────────────────────
@router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED)
async def request_password_reset(body: PasswordResetRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Always returns 202 so the response never reveals whether an account exists."""
    email = normalize_email(body.email)
    await enforce_simple_limit(request, "pwreset-ip", limit=settings.RATE_LIMIT_PASSWORD_RESET_PER_HOUR * 4, window_seconds=3600)
    await enforce_simple_limit(request, "pwreset-acct", limit=settings.RATE_LIMIT_PASSWORD_RESET_PER_HOUR, window_seconds=3600, identifier=email)

    user = await user_crud.get_by_email(db, email=email)
    if user and user.is_active:
        token = create_password_reset_token(user)
        link = f"{settings.FRONTEND_URL}/reset-password?{urlencode({'token': token})}"
        subject, text = mailer.password_reset_email(link)
        await mailer.send_email(to=user.email, subject=subject, text=text)
    return {"detail": "If an account exists for this email, a reset link has been sent."}


@router.post("/password-reset/confirm")
async def confirm_password_reset(body: PasswordResetConfirm, db: AsyncSession = Depends(get_db)):
    invalid = HTTPException(status_code=400, detail="This reset link is invalid or has expired.")
    try:
        payload = decode_token(body.token, "password_reset")
    except TokenError:
        raise invalid
    user = await user_crud.get(db, payload.get("user_id")) if payload.get("user_id") else None
    if not user or not user.is_active or not password_reset_token_matches(payload, user):
        raise invalid
    try:
        validate_password_strength(body.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await user_crud.set_password(db, user, body.new_password)
    await clear_login_failures(user.email)
    return {"detail": "Password updated. You can now sign in."}


@router.post("/change-password")
async def change_password(
    body: PasswordChange,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(get_current_active_user),
):
    await enforce_simple_limit(request, "pwchange", limit=10, window_seconds=3600, identifier=str(current_user.id))
    if not verify_password(body.current_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    try:
        validate_password_strength(body.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await user_crud.set_password(db, current_user, body.new_password)
    # Other sessions' refresh tokens are now invalid (issued before password_changed_at);
    # keep this session alive with a fresh family.
    session = await _issue_session(db, response, current_user)
    return {"detail": "Password updated.", "access_token": session["access_token"], "token_type": "bearer"}


# ── Development-only login ────────────────────────────────────────────────
@router.get("/dev-login")
async def dev_login(response: Response, email: str = "admin@lawfirm.com", db: AsyncSession = Depends(get_db)):
    """Password-less login for local development. Requires BOTH ENVIRONMENT=development
    and ENABLE_DEV_LOGIN=true; returns 404 otherwise."""
    if not (settings.is_development and settings.ENABLE_DEV_LOGIN):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    user = await user_crud.get_by_email(db, email=email)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such user; create it with scripts/seed.py")
    return await _issue_session(db, response, user)
