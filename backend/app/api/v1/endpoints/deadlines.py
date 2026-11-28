from datetime import datetime
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import TENANT_ALL_ROLES, TENANT_WRITE_ROLES, RoleChecker, ensure_same_org, get_db
from app.crud.crud_notification import notification_crud
from app.db.models.case import Case as DBCase
from app.db.models.deadline import Deadline as DBDeadline
from app.db.models.deadline import DeadlineSource, DeadlineStatus
from app.db.models.document import Document as DBDocument
from app.db.models.user import User as DBUser
from app.schemas.deadline import Deadline, DeadlineCreate, DeadlineStatusLiteral, DeadlineUpdate
from app.schemas.notification import NotificationCreate
from app.services.audit import log_audit

router = APIRouter()

writer = RoleChecker(TENANT_WRITE_ROLES)


async def _get_owned_deadline(db: AsyncSession, deadline_id: int, user: DBUser) -> DBDeadline:
    db_obj = await db.get(DBDeadline, deadline_id)
    if not db_obj or db_obj.organization_id != user.organization_id:
        raise HTTPException(status_code=404, detail="Deadline not found")
    return db_obj


async def _validate_refs(
    db: AsyncSession,
    user: DBUser,
    *,
    case_id: Optional[int] = None,
    document_id: Optional[int] = None,
    assignee_id: Optional[int] = None,
) -> None:
    if case_id is not None:
        ensure_same_org(await db.get(DBCase, case_id), user, label="Case")
    if document_id is not None:
        ensure_same_org(await db.get(DBDocument, document_id), user, label="Document")
    if assignee_id is not None:
        ensure_same_org(await db.get(DBUser, assignee_id), user, label="Assignee")


async def _notify_assignee(db: AsyncSession, deadline: DBDeadline, title: str, verb: str) -> None:
    if not deadline.assignee_id:
        return
    await notification_crud.create_notification(
        db,
        NotificationCreate(
            title=title,
            message=f"{verb}: {deadline.title or deadline.deadline_type.value}",
            type="deadline",
            user_id=deadline.assignee_id,
            organization_id=deadline.organization_id,
            link=f"/cases/{deadline.case_id}" if deadline.case_id else None,
        ),
    )


async def _audit(db: AsyncSession, user: DBUser, event: str, deadline: DBDeadline, extra: Optional[dict] = None) -> None:
    await log_audit(
        db,
        event_type=event,
        organization_id=user.organization_id,
        user_id=user.id,
        resource_type="deadline",
        resource_id=str(deadline.id),
        metadata_json={"date": deadline.deadline_date.isoformat() if deadline.deadline_date else None, **(extra or {})},
    )


@router.get("/", response_model=List[Deadline])
async def list_deadlines(
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_ALL_ROLES)),
    status: Optional[DeadlineStatusLiteral] = None,
    case_id: Optional[int] = None,
    include_completed: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> Any:
    """Firm deadlines, soonest first. ``status=suggested`` powers the AI-review queue."""
    query = select(DBDeadline).where(DBDeadline.organization_id == current_user.organization_id)
    if status:
        query = query.where(DBDeadline.status == status)
    else:
        query = query.where(DBDeadline.status != DeadlineStatus.DISMISSED.value)
    if case_id is not None:
        query = query.where(DBDeadline.case_id == case_id)
    if not include_completed:
        query = query.where(DBDeadline.is_completed.is_(False))
    result = await db.execute(query.order_by(DBDeadline.deadline_date.asc(), DBDeadline.id.asc()).offset(offset).limit(limit))
    return list(result.scalars().all())


@router.get("/summary")
async def deadlines_summary(
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(RoleChecker(TENANT_ALL_ROLES)),
) -> Any:
    """Counts of open deadlines by review status (e.g. the 'N suggestions to review' badge)."""
    result = await db.execute(
        select(DBDeadline.status, func.count(DBDeadline.id))
        .where(DBDeadline.organization_id == current_user.organization_id, DBDeadline.is_completed.is_(False))
        .group_by(DBDeadline.status)
    )
    counts = {status: count for status, count in result.all()}
    return {
        "suggested": counts.get(DeadlineStatus.SUGGESTED.value, 0),
        "confirmed": counts.get(DeadlineStatus.CONFIRMED.value, 0),
        "dismissed": counts.get(DeadlineStatus.DISMISSED.value, 0),
    }


@router.post("/", response_model=Deadline)
async def create_deadline(
    *,
    db: AsyncSession = Depends(get_db),
    deadline_in: DeadlineCreate,
    current_user: DBUser = Depends(writer),
) -> Any:
    """Create a deadline. Deadlines created by people are confirmed immediately."""
    await _validate_refs(
        db,
        current_user,
        case_id=deadline_in.case_id,
        document_id=deadline_in.document_id,
        assignee_id=deadline_in.assignee_id,
    )
    db_obj = DBDeadline(
        **deadline_in.model_dump(exclude_unset=True),
        created_by_id=current_user.id,
        organization_id=current_user.organization_id,
        status=DeadlineStatus.CONFIRMED.value,
        source=DeadlineSource.MANUAL.value,
        confirmed_by_id=current_user.id,
        confirmed_at=datetime.utcnow(),
        confidence_score=1.0,
    )
    db.add(db_obj)
    await db.commit()
    await db.refresh(db_obj)
    await _notify_assignee(db, db_obj, "New Deadline Assigned", "You have been assigned a new deadline")
    await _audit(db, current_user, "deadline_created", db_obj)
    return db_obj


@router.patch("/{deadline_id}", response_model=Deadline)
async def update_deadline(
    *,
    db: AsyncSession = Depends(get_db),
    deadline_id: int,
    deadline_in: DeadlineUpdate,
    current_user: DBUser = Depends(writer),
) -> Any:
    db_obj = await _get_owned_deadline(db, deadline_id, current_user)
    update_data = deadline_in.model_dump(exclude_unset=True)
    await _validate_refs(db, current_user, assignee_id=update_data.get("assignee_id"))

    if "is_completed" in update_data:
        if update_data["is_completed"] and not db_obj.is_completed:
            db_obj.completed_at = datetime.utcnow()
        elif not update_data["is_completed"]:
            db_obj.completed_at = None

    old_assignee = db_obj.assignee_id
    for field, value in update_data.items():
        setattr(db_obj, field, value)
    # Editing an AI suggestion is a human decision about it: treat as confirmation.
    if db_obj.status == DeadlineStatus.SUGGESTED.value and ({"deadline_date", "deadline_type"} & set(update_data)):
        db_obj.status = DeadlineStatus.CONFIRMED.value
        db_obj.confirmed_by_id = current_user.id
        db_obj.confirmed_at = datetime.utcnow()

    await db.commit()
    await db.refresh(db_obj)
    if db_obj.assignee_id and db_obj.assignee_id != old_assignee:
        await _notify_assignee(db, db_obj, "Deadline Reassigned", "A deadline has been reassigned to you")
    await _audit(db, current_user, "deadline_updated", db_obj, {"fields": sorted(update_data)})
    return db_obj


@router.post("/{deadline_id}/confirm", response_model=Deadline)
async def confirm_deadline(
    deadline_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(writer),
) -> Any:
    db_obj = await _get_owned_deadline(db, deadline_id, current_user)
    db_obj.status = DeadlineStatus.CONFIRMED.value
    db_obj.confirmed_by_id = current_user.id
    db_obj.confirmed_at = datetime.utcnow()
    await db.commit()
    await db.refresh(db_obj)
    await _audit(db, current_user, "deadline_confirmed", db_obj, {"source": db_obj.source})
    return db_obj


@router.post("/{deadline_id}/dismiss", response_model=Deadline)
async def dismiss_deadline(
    deadline_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: DBUser = Depends(writer),
) -> Any:
    db_obj = await _get_owned_deadline(db, deadline_id, current_user)
    db_obj.status = DeadlineStatus.DISMISSED.value
    db_obj.confirmed_by_id = current_user.id
    db_obj.confirmed_at = datetime.utcnow()
    await db.commit()
    await db.refresh(db_obj)
    await _audit(db, current_user, "deadline_dismissed", db_obj, {"source": db_obj.source})
    return db_obj


@router.delete("/{deadline_id}", response_model=dict)
async def delete_deadline(
    *,
    db: AsyncSession = Depends(get_db),
    deadline_id: int,
    current_user: DBUser = Depends(writer),
) -> Any:
    db_obj = await _get_owned_deadline(db, deadline_id, current_user)
    await _audit(db, current_user, "deadline_deleted", db_obj)
    await db.delete(db_obj)
    await db.commit()
    return {"message": "Deadline deleted successfully"}
