"""Recover documents whose processing was lost or stalled.

* PENDING documents whose enqueue never reached a worker (broker blip) are re-queued.
* PROCESSING documents whose heartbeat stopped (worker killed, OOM, deploy) for longer
  than the task hard time limit are re-queued.
* After MAX_PROCESSING_ATTEMPTS the document is marked FAILED with a reason, so the
  UI shows a Retry button instead of a spinner forever.

Never marks unfinished work as completed.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select

from app.core.config import settings
from app.db.models.document import Document, DocumentProcessingStatus

logger = logging.getLogger(__name__)


def _stale_processing_cutoff(now: datetime) -> datetime:
    hard_limit = int(os.getenv("CELERY_TASK_TIME_LIMIT", "3600"))
    minutes = max(int(settings.DOCUMENT_STUCK_MINUTES or 30), hard_limit // 60 + 10)
    return now - timedelta(minutes=minutes)


async def reap_stuck_documents(session_factory=None, *, batch_size: int = 200) -> dict:
    from app.db.session import AsyncSessionLocal
    from app.services import document_queue
    from app.services.document_pipeline import MAX_PROCESSING_ATTEMPTS
    from app.services.storage import resolve_document_key

    session_factory = session_factory or AsyncSessionLocal
    now = datetime.utcnow()
    pending_cutoff = now - timedelta(minutes=max(5, int(settings.DOCUMENT_STUCK_MINUTES or 30) // 3))
    processing_cutoff = _stale_processing_cutoff(now)
    heartbeat = func.coalesce(Document.last_heartbeat_at, Document.updated_at)

    requeued, failed = 0, 0
    to_dispatch: list[tuple[int, str, int | None, int | None, str]] = []

    async with session_factory() as db:
        res = await db.execute(
            select(Document)
            .where(
                or_(
                    (Document.processing_status == DocumentProcessingStatus.PENDING) & (heartbeat < pending_cutoff),
                    (Document.processing_status == DocumentProcessingStatus.PROCESSING) & (heartbeat < processing_cutoff),
                )
            )
            .order_by(heartbeat.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
        for doc in res.scalars().all():
            if doc.processing_stage == "test_upload_bypass":
                continue
            key = resolve_document_key(doc)
            if (doc.processing_attempts or 0) >= MAX_PROCESSING_ATTEMPTS or not key:
                doc.processing_status = DocumentProcessingStatus.FAILED
                doc.processing_stage = "failed"
                doc.failure_reason = "processing_failed_after_retries" if key else "file_missing"
                failed += 1
                continue
            run_id = document_queue.prepare_run(doc, stage="requeued")
            to_dispatch.append((doc.id, key, doc.uploaded_by_user_id, doc.organization_id, run_id))
            requeued += 1
        await db.commit()

    for document_id, key, user_id, org_id, run_id in to_dispatch:
        document_queue.dispatch(document_id, file_ref=key, user_id=user_id, organization_id=org_id, run_id=run_id)

    if requeued or failed:
        logger.warning("reaper requeued=%d failed=%d", requeued, failed)
    return {"requeued": requeued, "failed": failed}
