"""
Organization Management Endpoints
Allows organization admins to manage members and roles
"""
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.core.dependencies import get_db, RoleChecker
from app.db.models.user import User as DBUser, UserRole
from app.db.models.organization import Organization as DBOrganization

router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.get("/{org_id}/members", response_model=List[dict])
async def list_org_members(
    org_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT])),
):
    # Members of an organization are visible only to that organization (and platform admins).
    if current_user.role != UserRole.ADMIN and current_user.organization_id != org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    org = await db.get(DBOrganization, org_id)
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    result = await db.execute(select(DBUser).filter(DBUser.organization_id == org_id))
    members = result.scalars().all()

    return [
        {
            "id": m.id,
            "email": m.email,
            "full_name": m.full_name,
            "role": m.role.value if m.role else "unassigned",
            "is_active": m.is_active,
            "is_org_admin": m.role == UserRole.ORG_ADMIN,
        }
        for m in members
    ]


@router.put("/{org_id}/members/{user_id}/role", response_model=dict)
async def update_member_role(
    org_id: int,
    user_id: int,
    new_role: str,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN])),
):
    try:
        role_enum = UserRole(new_role)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid role.")

    if role_enum == UserRole.ADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Use system admin endpoints to assign ADMIN role")

    if current_user.role == UserRole.ORG_ADMIN and current_user.organization_id != org_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Can only manage your own organization")

    user = await db.get(DBUser, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if user.organization_id != org_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User does not belong to this organization")

    if current_user.id == user_id and current_user.role == UserRole.ORG_ADMIN and role_enum != UserRole.ORG_ADMIN:
        result = await db.execute(
            select(DBUser).filter(DBUser.organization_id == org_id, DBUser.role == UserRole.ORG_ADMIN, DBUser.id != user_id)
        )
        if not result.scalars().all():
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cannot remove the last organization admin.")

    old_role = user.role
    user.role = role_enum
    db.add(user)
    await db.commit()
    await db.refresh(user)

    return {"id": user.id, "email": user.email, "old_role": old_role.value if old_role else None, "new_role": role_enum.value}


@router.post("/{org_id}/members/{user_id}/deactivate", response_model=dict)
async def deactivate_member(
    org_id: int,
    user_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN])),
):
    if current_user.role == UserRole.ORG_ADMIN and current_user.organization_id != org_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Can only manage your own organization")

    user = await db.get(DBUser, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if user.organization_id != org_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User does not belong to this organization")
    if current_user.id == user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cannot deactivate your own account")

    user.is_active = False
    db.add(user)
    await db.commit()
    await db.refresh(user)

    return {"id": user.id, "email": user.email, "is_active": user.is_active}


@router.get("/audit-logs", response_model=dict)
async def get_org_audit_logs(
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ORG_ADMIN])),
):
    """
    Get organization audit logs.
    Each log entry includes the full name and email of the user who performed
    the action — Org Admins need to know exactly who did what within their org.
    Users outside this organization are never visible (strict org_id filter).
    """
    from app.db.models.audit_log import AuditLog

    if limit > 500:
        limit = 500

    # JOIN audit_logs with users so we can return name + email in one query
    query = (
        select(AuditLog, DBUser.full_name, DBUser.email)
        .outerjoin(DBUser, DBUser.id == AuditLog.user_id)
        .filter(AuditLog.organization_id == current_user.organization_id)
        .order_by(AuditLog.timestamp.desc())
        .offset(offset)
        .limit(limit)
    )

    result = await db.execute(query)
    rows = result.all()   # each row = (AuditLog, full_name | None, email | None)

    count_query = select(func.count(AuditLog.id)).filter(
        AuditLog.organization_id == current_user.organization_id
    )
    total_count = await db.scalar(count_query)

    return {
        "items": [
            {
                "id": log.id,
                "event_type": log.event_type,
                # Who performed the action — name takes priority, email is fallback
                "user_id": log.user_id,
                "user_full_name": full_name or None,
                "user_email": email or None,
                "resource_type": log.resource_type,
                "resource_id": log.resource_id,
                "http_method": log.http_method,
                "path": log.path,
                "status_code": log.status_code,
                "ip_address": log.ip_address,
                "timestamp": log.timestamp.isoformat(),
                "hash": log.hash,
                "previous_hash": log.previous_hash,
            }
            for log, full_name, email in rows
        ],
        "total": total_count,
        "limit": limit,
        "offset": offset,
    }


@router.get("/{org_id}", response_model=dict)
async def get_org_details(
    org_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN, UserRole.ORG_ADMIN, UserRole.LAWYER, UserRole.ASSISTANT])),
):
    org = await db.get(DBOrganization, org_id)
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    if current_user.organization_id != org_id and current_user.role not in [UserRole.ADMIN]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view this organization")

    result = await db.execute(
        select(DBUser.role, func.count(DBUser.id)).filter(DBUser.organization_id == org_id).group_by(DBUser.role)
    )
    role_counts = {role: count for role, count in result.all()}

    return {
        "id": org.id,
        "name": org.name,
        "ai_battery_save_mode": org.ai_battery_save_mode,
        "require_mfa": bool(org.require_mfa),
        "ai_processing_policy": org.ai_processing_policy or "allowed",
        "created_at": org.created_at,
        "member_count": sum(role_counts.values()),
        "role_distribution": {role.value if role else "unassigned": count for role, count in role_counts.items()},
    }


@router.patch("/{org_id}/settings", response_model=dict)
async def update_org_settings(
    org_id: int,
    settings_update: dict,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ADMIN])),
):
    org = await db.get(DBOrganization, org_id)
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")

    if "ai_battery_save_mode" in settings_update:
        org.ai_battery_save_mode = settings_update["ai_battery_save_mode"]

    db.add(org)
    await db.commit()
    await db.refresh(org)

    return {"id": org.id, "name": org.name, "ai_battery_save_mode": org.ai_battery_save_mode}



# ── Firm security & AI data policy (org admins of their own firm) ────────
from typing import Literal  # noqa: E402

from pydantic import BaseModel  # noqa: E402

from app.services.audit import log_audit  # noqa: E402


class SecurityPolicyUpdate(BaseModel):
    require_mfa: bool


class AIPolicyUpdate(BaseModel):
    policy: Literal["allowed", "redacted", "self_hosted_only"]


async def _own_org_for_admin(db: AsyncSession, org_id: int, current_user: DBUser) -> DBOrganization:
    if current_user.organization_id != org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    org = await db.get(DBOrganization, org_id)
    if not org:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    return org


@router.patch("/{org_id}/security", response_model=dict)
async def update_security_policy(
    org_id: int,
    body: SecurityPolicyUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ORG_ADMIN])),
):
    org = await _own_org_for_admin(db, org_id, current_user)
    if body.require_mfa and not current_user.mfa_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Enable two-factor authentication on your own account before requiring it for the firm.",
        )
    org.require_mfa = body.require_mfa
    await db.commit()
    from app.core.dependencies import invalidate_org_policy_cache

    invalidate_org_policy_cache(org.id)
    await log_audit(db, event_type="org_security_policy_updated", organization_id=org.id, user_id=current_user.id,
                    resource_type="organization", resource_id=str(org.id), metadata_json={"require_mfa": body.require_mfa})
    return {"require_mfa": bool(org.require_mfa)}


@router.patch("/{org_id}/ai-policy", response_model=dict)
async def update_ai_policy(
    org_id: int,
    body: AIPolicyUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker([UserRole.ORG_ADMIN])),
):
    org = await _own_org_for_admin(db, org_id, current_user)
    org.ai_processing_policy = body.policy
    await db.commit()
    from app.services.ai_policy import invalidate_policy_cache

    invalidate_policy_cache(org.id)
    await log_audit(db, event_type="org_ai_policy_updated", organization_id=org.id, user_id=current_user.id,
                    resource_type="organization", resource_id=str(org.id), metadata_json={"policy": body.policy})
    return {"ai_processing_policy": org.ai_processing_policy}
