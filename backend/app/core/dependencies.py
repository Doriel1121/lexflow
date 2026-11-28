"""Authentication and tenant-isolation dependencies.

Tenancy rules (enforced here, not in middleware):
  * Every tenant-data route requires a user that belongs to an organization and
    is not a platform administrator (``require_tenant_context``). Platform admins
    use the aggregated ``/v1/admin/*`` endpoints and never read firm data.
  * The query/resource helpers below have NO admin bypass: a route that forgets
    the router-level guard still cannot read another organization's rows.
"""
from typing import Annotated, List, Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from pydantic import ValidationError
from sqlalchemy import false, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_access_token
from app.db.models.user import User as DBUser
from app.db.models.user import UserRole
from app.db.session import get_db
from app.schemas.token import TokenData

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/v1/auth/login")

__all__ = [
    "get_db",
    "get_current_user",
    "get_current_active_user",
    "get_current_active_superuser",
    "get_current_org",
    "require_tenant_context",
    "apply_org_filter",
    "apply_user_org_filter",
    "verify_resource_access",
    "ensure_same_org",
    "RoleChecker",
    "is_platform_admin",
]


def _role_value(user: DBUser) -> Optional[str]:
    role = getattr(user, "role", None)
    if role is None:
        return None
    return role.value if hasattr(role, "value") else str(role)


def is_platform_admin(user: DBUser) -> bool:
    return bool(getattr(user, "is_superuser", False)) or _role_value(user) == UserRole.ADMIN.value


async def get_current_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    token: Annotated[str, Depends(oauth2_scheme)],
) -> DBUser:
    """Return the user represented by a valid access token (looked up fresh from the DB)."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    payload = decode_access_token(token)
    if payload is None:
        raise credentials_exception
    try:
        token_data = TokenData(**payload)
    except ValidationError:
        raise credentials_exception

    if token_data.user_id is not None:
        result = await db.execute(select(DBUser).filter(DBUser.id == token_data.user_id))
    elif token_data.email:
        result = await db.execute(select(DBUser).filter(DBUser.email == token_data.email.lower()))
    else:
        raise credentials_exception

    user = result.scalars().first()
    if not user:
        raise credentials_exception

    # Access tokens issued before a password change are rejected.
    issued_at = payload.get("iat")
    changed = getattr(user, "password_changed_at", None)
    if issued_at and changed:
        from datetime import datetime, timedelta

        if datetime.utcfromtimestamp(int(issued_at)) < changed - timedelta(seconds=5):
            raise credentials_exception

    if user.role is None:
        user.role = UserRole.LAWYER

    request.state.user = user
    return user


async def get_current_active_user(
    current_user: Annotated[DBUser, Depends(get_current_user)],
) -> DBUser:
    if not current_user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account is deactivated")
    if current_user.role not in list(UserRole):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid role")
    return current_user


async def get_current_active_superuser(
    current_user: Annotated[DBUser, Depends(get_current_active_user)],
) -> DBUser:
    if not current_user.is_superuser:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The user doesn't have enough privileges")
    return current_user


_ORG_POLICY_CACHE: dict[int, tuple[float, bool]] = {}
_ORG_POLICY_TTL = 60.0


async def org_requires_mfa(db: AsyncSession, organization_id: int) -> bool:
    import time

    from app.db.models.organization import Organization

    cached = _ORG_POLICY_CACHE.get(organization_id)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    result = await db.execute(select(Organization.require_mfa).where(Organization.id == organization_id))
    value = bool(result.scalar_one_or_none())
    _ORG_POLICY_CACHE[organization_id] = (time.monotonic() + _ORG_POLICY_TTL, value)
    return value


def invalidate_org_policy_cache(organization_id: int) -> None:
    _ORG_POLICY_CACHE.pop(organization_id, None)


async def require_tenant_context(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[DBUser, Depends(get_current_active_user)],
) -> DBUser:
    """Router-level guard for tenant-data endpoints: firm member, not a platform
    admin, firm MFA policy satisfied. Also scopes the DB session to the firm so
    Postgres row-level security backs up every query."""
    if is_platform_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Platform administrators cannot access firm data. Use the admin console.",
        )
    if current_user.organization_id is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your account is not linked to an organization.")
    if not getattr(current_user, "mfa_enabled", False) and await org_requires_mfa(db, current_user.organization_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="MFA_SETUP_REQUIRED")

    from app.db.session import bind_tenant

    await bind_tenant(db, current_user.organization_id)
    return current_user


async def get_current_org(
    current_user: Annotated[DBUser, Depends(require_tenant_context)],
) -> int:
    """Organization id of the current tenant user (never None)."""
    return current_user.organization_id


def apply_org_filter(query, model, org_id: Optional[int]):
    """Filter by organization; with no org, match nothing (fail closed)."""
    if not hasattr(model, "organization_id"):
        return query
    if org_id is None:
        return query.where(false())
    return query.where(model.organization_id == org_id)


def apply_user_org_filter(query, model, user_id: int, org_id: Optional[int], user_role: Optional[str] = None):
    """Scope a query to the caller's organization (or, for legacy org-less users, to rows
    they own). There is deliberately no admin bypass. ``user_role`` is accepted for
    backwards compatibility and ignored."""
    if org_id is not None and hasattr(model, "organization_id"):
        return query.where(model.organization_id == org_id)
    for owner_attr in ("uploaded_by_user_id", "created_by_user_id", "user_id"):
        if hasattr(model, owner_attr):
            return query.where(getattr(model, owner_attr) == user_id)
    return query.where(false())


def verify_resource_access(resource, current_user: DBUser) -> None:
    """Raise 404 unless ``resource`` belongs to the caller's organization (or, for
    legacy org-less users, was created by them). 404 avoids confirming existence."""
    not_found = HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    if resource is None:
        raise not_found
    org_id = current_user.organization_id
    if org_id is not None and hasattr(resource, "organization_id"):
        if resource.organization_id != org_id:
            raise not_found
        return
    for owner_attr in ("uploaded_by_user_id", "created_by_user_id", "user_id"):
        if hasattr(resource, owner_attr) and getattr(resource, owner_attr) == current_user.id:
            return
    raise not_found


def ensure_same_org(resource, current_user: DBUser, *, label: str = "Resource") -> None:
    """Validate a foreign id supplied in a request body (case_id, client_id, ...)."""
    if resource is None or getattr(resource, "organization_id", None) != current_user.organization_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{label} not found")


class RoleChecker:
    """Dependency that enforces one of ``allowed_roles``. Superusers pass."""

    def __init__(self, allowed_roles: List[UserRole]):
        self.allowed_roles = allowed_roles

    def __call__(self, user: Annotated[DBUser, Depends(get_current_active_user)]):
        if getattr(user, "is_superuser", False):
            return user
        if user.role not in self.allowed_roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Operation not permitted")
        return user


# Write-capable tenant roles (VIEWER is read-only).
TENANT_WRITE_ROLES = [UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT]
TENANT_ALL_ROLES = [UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT, UserRole.VIEWER]
