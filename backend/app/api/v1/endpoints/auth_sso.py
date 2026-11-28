"""Single sign-on (Google, Microsoft Entra ID) — mounted under /v1/auth.

Security model:
  * CSRF: the OAuth ``state`` is a random nonce that must match a signed,
    short-lived, httpOnly cookie (which also records login vs. link mode).
  * Identities are matched by the provider's immutable subject (Microsoft
    ``tid:oid``, Google ``sub``) through ``user_identities`` — never by a mutable
    email claim. Automatic first-time linking by email only happens when the
    provider asserts the email is verified (Google ``email_verified``; Microsoft
    ``xms_edov`` = domain-owner verified). Otherwise the user links from Settings
    while signed in.
  * No self-signup via SSO: accounts come from registration or invitations.
  * Sessions are delivered via the refresh cookie; tokens never appear in URLs
    (an MFA-enabled user gets a 5-minute ``mfa_token`` that is useless alone).
"""
from __future__ import annotations

import logging
import secrets
from datetime import datetime
from typing import Optional
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_active_user, get_db
from app.core.security import TokenError, create_mfa_token, create_oauth_state, decode_token
from app.crud.user import normalize_email
from app.db.models.identity import UserIdentity
from app.db.models.user import User as DBUser
from app.services.audit import log_audit

logger = logging.getLogger(__name__)
router = APIRouter()

STATE_COOKIE = "oauth_state"
STATE_COOKIE_PATH = "/v1/auth"


class ProviderConfig:
    def __init__(self, name: str) -> None:
        self.name = name
        if name == "google":
            self.client_id = settings.GOOGLE_CLIENT_ID
            self.client_secret = settings.GOOGLE_CLIENT_SECRET
            self.authorize_url = "https://accounts.google.com/o/oauth2/v2/auth"
            self.token_url = "https://oauth2.googleapis.com/token"
            self.scope = "openid email profile"
        elif name == "microsoft":
            tenant = settings.MICROSOFT_TENANT or "organizations"
            self.client_id = settings.MICROSOFT_CLIENT_ID
            self.client_secret = settings.MICROSOFT_CLIENT_SECRET
            self.authorize_url = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize"
            self.token_url = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
            self.scope = "openid email profile"
        else:
            raise HTTPException(status_code=400, detail="Unsupported provider")

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def redirect_uri(self) -> str:
        return f"{settings.PUBLIC_API_URL}/v1/auth/callback/{self.name}"


def _frontend(path: str, **params: str) -> str:
    query = urlencode({k: v for k, v in params.items() if v})
    return f"{settings.FRONTEND_URL}{path}" + (f"?{query}" if query else "")


def _authorize_redirect(cfg: ProviderConfig, *, mode: str, user_id: Optional[int]) -> tuple[str, str]:
    nonce, state_token = create_oauth_state(provider=cfg.name, mode=mode, user_id=user_id)
    params = {
        "client_id": cfg.client_id,
        "redirect_uri": cfg.redirect_uri,
        "response_type": "code",
        "scope": cfg.scope,
        "state": nonce,
        "prompt": "select_account",
    }
    return f"{cfg.authorize_url}?{urlencode(params)}", state_token


def _set_state_cookie(response: Response, state_token: str) -> None:
    response.set_cookie(
        STATE_COOKIE,
        state_token,
        max_age=600,
        httponly=True,
        secure=not (settings.is_development or settings.is_test),
        samesite="lax",
        path=STATE_COOKIE_PATH,
    )


async def _exchange_code(cfg: ProviderConfig, code: str) -> dict:
    """Return normalized claims: {subject, email, email_verified, name}."""
    async with httpx.AsyncClient(timeout=15) as client:
        token_resp = await client.post(
            cfg.token_url,
            data={
                "code": code,
                "client_id": cfg.client_id,
                "client_secret": cfg.client_secret,
                "redirect_uri": cfg.redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        tokens = token_resp.json()
        if token_resp.status_code >= 400 or "id_token" not in tokens:
            raise ValueError("token exchange failed")
        # The ID token comes straight from the provider's token endpoint over TLS, so
        # (per OIDC Core §3.1.3.7) TLS authenticates the issuer; we still check aud/exp.
        claims = jwt.decode(
            tokens["id_token"],
            options={"verify_signature": False, "verify_exp": True},
            audience=cfg.client_id,
            algorithms=["RS256"],
        )
    if cfg.name == "google":
        return {
            "subject": str(claims.get("sub") or ""),
            "email": normalize_email(claims.get("email")),
            "email_verified": bool(claims.get("email_verified")),
            "name": claims.get("name"),
        }
    tid, oid = claims.get("tid"), claims.get("oid")
    email = claims.get("email") or claims.get("preferred_username")
    return {
        "subject": f"{tid}:{oid}" if tid and oid else "",
        "email": normalize_email(email),
        # Only trust the email for auto-linking when Entra asserts domain ownership.
        "email_verified": bool(claims.get("xms_edov")),
        "name": claims.get("name"),
    }


async def _validate_state(request: Request, provider: str, state: Optional[str]) -> dict:
    cookie = request.cookies.get(STATE_COOKIE)
    if not state or not cookie:
        raise ValueError("missing state")
    try:
        payload = decode_token(cookie, "oauth_state")
    except TokenError as exc:
        raise ValueError("bad state") from exc
    if payload.get("provider") != provider or not secrets.compare_digest(str(payload.get("nonce", "")), state):
        raise ValueError("state mismatch")
    return payload


# ── Public endpoints ──────────────────────────────────────────────────────
@router.get("/providers")
async def sso_providers():
    return {name: ProviderConfig(name).configured for name in ("google", "microsoft")}


@router.get("/login/{provider}")
async def sso_login(provider: str):
    cfg = ProviderConfig(provider)
    if not cfg.configured:
        raise HTTPException(status_code=501, detail=f"{provider.title()} sign-in is not configured.")
    url, state_token = _authorize_redirect(cfg, mode="login", user_id=None)
    redirect = RedirectResponse(url)
    _set_state_cookie(redirect, state_token)
    return redirect


@router.get("/callback/{provider}")
async def sso_callback(
    provider: str,
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    from app.api.v1.endpoints.auth import _issue_session

    cfg = ProviderConfig(provider)
    try:
        state_payload = await _validate_state(request, provider, state)
    except ValueError:
        return RedirectResponse(_frontend("/auth/callback", error="invalid_state"))
    mode = state_payload.get("mode")
    error_path = "/settings" if mode == "link" else "/auth/callback"
    error_key = "link_error" if mode == "link" else "error"

    def fail(code_name: str) -> RedirectResponse:
        redirect = RedirectResponse(_frontend(error_path, **{error_key: code_name}))
        redirect.delete_cookie(STATE_COOKIE, path=STATE_COOKIE_PATH)
        return redirect

    if not code or not cfg.configured:
        return fail("oauth_failed")
    try:
        claims = await _exchange_code(cfg, code)
    except (httpx.HTTPError, ValueError, jwt.PyJWTError):
        return fail("oauth_failed")
    if not claims["subject"]:
        return fail("oauth_failed")

    identity = (
        await db.execute(
            select(UserIdentity).where(UserIdentity.provider == provider, UserIdentity.subject == claims["subject"])
        )
    ).scalar_one_or_none()

    # ── Link mode: attach this external identity to the signed-in user ──
    if mode == "link":
        user = await db.get(DBUser, int(state_payload.get("uid") or 0))
        if not user or not user.is_active:
            return fail("oauth_failed")
        if identity and identity.user_id != user.id:
            return fail("already_linked_elsewhere")
        if not identity:
            db.add(UserIdentity(user_id=user.id, provider=provider, subject=claims["subject"], email=claims["email"]))
            await db.commit()
        await log_audit(db, event_type="identity_linked", organization_id=user.organization_id, user_id=user.id,
                        resource_type="user", resource_id=str(user.id), metadata_json={"provider": provider})
        redirect = RedirectResponse(_frontend("/settings", linked=provider))
        redirect.delete_cookie(STATE_COOKIE, path=STATE_COOKIE_PATH)
        return redirect

    # ── Login mode ──
    user: Optional[DBUser] = await db.get(DBUser, identity.user_id) if identity else None
    if user is None:
        if not (claims["email"] and claims["email_verified"]):
            return fail("no_linked_account" if claims["email"] else "email_not_verified")
        user = (
            await db.execute(select(DBUser).where(func.lower(DBUser.email) == claims["email"]))
        ).scalar_one_or_none()
        if user is None:
            return fail("no_linked_account")  # no self-signup through SSO
        db.add(UserIdentity(user_id=user.id, provider=provider, subject=claims["subject"], email=claims["email"]))
    if not user.is_active:
        return fail("account_disabled")
    if identity:
        identity.last_used_at = datetime.utcnow()
    await db.commit()

    if user.mfa_enabled:
        redirect = RedirectResponse(_frontend("/auth/callback", mfa_token=create_mfa_token(user)))
    else:
        redirect = RedirectResponse(_frontend("/auth/callback"))
        await _issue_session(db, redirect, user)
    redirect.delete_cookie(STATE_COOKIE, path=STATE_COOKIE_PATH)
    return redirect


# ── Authenticated: manage linked identities ──────────────────────────────
@router.get("/identities")
async def list_identities(db: AsyncSession = Depends(get_db), current_user: DBUser = Depends(get_current_active_user)):
    rows = await db.execute(select(UserIdentity.provider).where(UserIdentity.user_id == current_user.id))
    return {"linked": sorted({r[0] for r in rows.all()})}


@router.post("/link/{provider}")
async def start_link(provider: str, current_user: DBUser = Depends(get_current_active_user)):
    cfg = ProviderConfig(provider)
    if not cfg.configured:
        raise HTTPException(status_code=501, detail=f"{provider.title()} sign-in is not configured.")
    url, state_token = _authorize_redirect(cfg, mode="link", user_id=current_user.id)
    response = JSONResponse({"authorize_url": url})
    _set_state_cookie(response, state_token)
    return response


@router.delete("/link/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def unlink(provider: str, db: AsyncSession = Depends(get_db), current_user: DBUser = Depends(get_current_active_user)):
    rows = (
        await db.execute(
            select(UserIdentity).where(UserIdentity.user_id == current_user.id, UserIdentity.provider == provider)
        )
    ).scalars().all()
    if not rows:
        raise HTTPException(status_code=404, detail="Not linked")
    # Every LexFlow account has a password (registration/invite), so unlinking never locks the user out.
    for row in rows:
        await db.delete(row)
    await db.commit()
    await log_audit(db, event_type="identity_unlinked", organization_id=current_user.organization_id,
                    user_id=current_user.id, resource_type="user", resource_id=str(current_user.id),
                    metadata_json={"provider": provider})
    return Response(status_code=status.HTTP_204_NO_CONTENT)
