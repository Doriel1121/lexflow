from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import RoleChecker, get_db
from app.core.rate_limit import enforce_simple_limit
from app.core.security import (
    TokenError,
    create_invite_token,
    decode_token,
    get_password_hash,
    validate_password_strength,
)
from app.crud.user import normalize_email, user_crud
from app.db.models.organization import Organization
from app.db.models.user import User as DBUser
from app.db.models.user import UserRole
from app.services import mailer
from app.services.audit import log_audit

router = APIRouter()

# Roles an organization admin may grant. Platform ADMIN is never assignable by invite.
INVITABLE_ROLES = {UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT, UserRole.VIEWER}


class InviteRequest(BaseModel):
    email: EmailStr
    role: UserRole = UserRole.LAWYER


class InviteAccept(BaseModel):
    token: str = Field(min_length=10, max_length=4096)
    password: str = Field(min_length=1, max_length=256)
    full_name: str = Field(min_length=1, max_length=200)
    accept_terms: bool = False


@router.post("/")
async def send_invite(
    invite_in: InviteRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ORG_ADMIN])),
) -> Any:
    """Invite a member to the current organization (org admins only)."""
    if not current_user.organization_id:
        raise HTTPException(status_code=400, detail="You do not belong to an organization.")
    if invite_in.role not in INVITABLE_ROLES:
        raise HTTPException(status_code=403, detail="This role cannot be assigned by invitation.")
    await enforce_simple_limit(request, "invite", limit=50, window_seconds=3600, identifier=str(current_user.organization_id))

    email = normalize_email(invite_in.email)
    if await user_crud.get_by_email(db, email=email):
        raise HTTPException(status_code=400, detail="A user with this email already exists.")

    org = await db.get(Organization, current_user.organization_id)
    token = create_invite_token(
        email=email,
        organization_id=current_user.organization_id,
        role=invite_in.role.value,
        invited_by=current_user.id,
    )
    invite_link = f"{settings.FRONTEND_URL}/auth/accept-invite?{urlencode({'token': token})}"
    subject, text = mailer.invitation_email(
        invite_link, org.name if org else "LexFlow", current_user.full_name or current_user.email
    )
    sent = await mailer.send_email(to=email, subject=subject, text=text)

    await log_audit(
        db,
        event_type="member_invited",
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        resource_type="invitation",
        metadata_json={"role": invite_in.role.value, "email_sent": sent},
    )
    # The link is returned to the inviting admin so it can also be shared manually.
    return {"message": "Invite sent" if sent else "Invite created (email delivery unavailable)", "invite_link": invite_link, "email_sent": sent}


@router.post("/accept")
async def accept_invite(accept_in: InviteAccept, request: Request, db: AsyncSession = Depends(get_db)) -> Any:
    """Create an account from an invitation link."""
    await enforce_simple_limit(request, "invite-accept", limit=20, window_seconds=3600)
    invalid = HTTPException(status_code=400, detail="This invitation is invalid or has expired.")
    try:
        payload = decode_token(accept_in.token, "invite")
    except TokenError:
        raise invalid

    email = normalize_email(payload.get("email"))
    org_id = payload.get("org_id")
    try:
        role = UserRole(payload.get("role") or UserRole.LAWYER.value)
    except ValueError:
        raise invalid
    if not email or not org_id or role not in INVITABLE_ROLES:
        raise invalid
    if not accept_in.accept_terms:
        raise HTTPException(status_code=400, detail="You must accept the Terms of Service and Privacy Policy.")
    try:
        validate_password_strength(accept_in.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    org = await db.get(Organization, int(org_id))
    if not org or not getattr(org, "is_active", True):
        raise invalid
    if await user_crud.get_by_email(db, email=email):
        raise HTTPException(status_code=400, detail="Account already registered. Please sign in.")

    user = DBUser(
        email=email,
        hashed_password=get_password_hash(accept_in.password),
        full_name=accept_in.full_name.strip(),
        is_active=True,
        is_superuser=False,
        role=role,
        organization_id=org.id,
        terms_accepted_at=datetime.utcnow(),
        terms_version=settings.TERMS_VERSION,
        password_changed_at=datetime.utcnow(),
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Account already registered. Please sign in.")

    await log_audit(
        db,
        event_type="invitation_accepted",
        organization_id=org.id,
        user_id=user.id,
        resource_type="user",
        resource_id=str(user.id),
        metadata_json={"role": role.value},
    )
    return {"message": "Account created successfully. You may now sign in."}
