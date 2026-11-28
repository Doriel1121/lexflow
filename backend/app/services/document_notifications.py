"""Document processing notifications.

* Live progress (``DOCUMENT_STATUS_UPDATE``) is ephemeral: ONE message on the
  organization channel (every connected member receives it), no DB rows.
* Persisted notifications for document events go to the people who care — the
  uploader and the case's assigned lawyer — not one row per firm member.
  (A 100-person firm importing 10k documents previously produced ~2M rows.)
"""
from __future__ import annotations

import logging
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.notification import Notification
from app.db.models.user import User

logger = logging.getLogger(__name__)

EPHEMERAL_EVENT_TYPES = {"DOCUMENT_STATUS_UPDATE"}


def publish_notification_for_users(user_ids: Iterable[int], message: dict) -> None:
    from app.api.ws.notifications import publish_notification_sync

    for user_id in user_ids:
        publish_notification_sync(user_id, message)


def _publish_org_event(organization_id: int, message: dict) -> None:
    from app.api.ws.notifications import publish_org_event_sync

    publish_org_event_sync(organization_id, message)


async def _document_context(db: AsyncSession, document_id: int) -> tuple[Optional[int], list[int]]:
    """Return (case_id, interested_user_ids) for a document."""
    from app.db.models.case import Case
    from app.db.models.document import Document

    row = (
        await db.execute(
            select(Document.case_id, Document.uploaded_by_user_id, Case.assigned_lawyer_id)
            .outerjoin(Case, Case.id == Document.case_id)
            .where(Document.id == document_id)
        )
    ).first()
    if not row:
        return None, []
    case_id, uploader_id, lawyer_id = row
    recipients = [uid for uid in dict.fromkeys([uploader_id, lawyer_id]) if uid]
    return case_id, recipients


async def create_org_notification(
    db: AsyncSession,
    *,
    organization_id: int,
    event_type: str,
    title: str,
    message: str,
    source_type: Optional[str] = None,
    source_id: Optional[int] = None,
    extra_payload: Optional[dict] = None,
    recipient_user_ids: Optional[list[int]] = None,
) -> int:
    ws_payload = {"type": event_type, "title": title, "message": message, "source_type": source_type}
    case_id = None
    if source_type == "document" and source_id is not None:
        ws_payload["document_id"] = source_id
        case_id, document_recipients = await _document_context(db, source_id)
        ws_payload["case_id"] = case_id
        if recipient_user_ids is None:
            recipient_user_ids = document_recipients
    if isinstance(extra_payload, dict) and extra_payload:
        ws_payload.update(extra_payload)

    # Everyone in the firm gets the live event (document lists refresh); no rows.
    _publish_org_event(organization_id, ws_payload)
    if event_type in EPHEMERAL_EVENT_TYPES:
        return 0

    if recipient_user_ids is None:
        result = await db.execute(
            select(User.id).where(User.organization_id == organization_id, User.is_active.is_(True))
        )
        recipient_user_ids = list(result.scalars().all())

    for user_id in recipient_user_ids:
        db.add(
            Notification(
                user_id=user_id,
                organization_id=organization_id,
                type=event_type,
                title=title,
                message=message,
                link=f"/cases/{case_id}" if case_id else None,
                source_type=source_type,
                source_id=source_id,
                read=False,
            )
        )
    await db.commit()
    # Personal channel: drives the notification bell for the recipients.
    publish_notification_for_users(recipient_user_ids, {**ws_payload, "persisted": True})
    logger.info("notification type=%s recipients=%d org=%s", event_type, len(recipient_user_ids), organization_id)
    return len(recipient_user_ids)


async def emit_document_status_update(
    db: AsyncSession,
    *,
    organization_id: int,
    document_id: int,
    stage: str,
    progress: float,
    status: str = "processing",
) -> None:
    """Real-time progress for every connected member of the firm (one Redis publish)."""
    try:
        from app.db.models.document import Document

        case_id = (await db.execute(select(Document.case_id).where(Document.id == document_id))).scalar_one_or_none()
        _publish_org_event(
            organization_id,
            {
                "type": "DOCUMENT_STATUS_UPDATE",
                "document_id": document_id,
                "case_id": case_id,
                "stage": stage,
                "progress": round(float(progress), 1),
                "status": status,
            },
        )
    except Exception as e:
        logger.warning("[Doc %s] Failed to emit WebSocket status update: %s", document_id, type(e).__name__)
