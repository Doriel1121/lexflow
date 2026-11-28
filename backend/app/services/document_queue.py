"""Single entry point for (re)queueing document processing.

Every run gets a fresh ``processing_run_id``; the pipeline ignores stale runs, so
redelivered or duplicated messages are harmless. If the broker is unreachable the
document stays PENDING and the reaper requeues it — uploads never fail because
the queue is briefly down, and heavy work never runs inside an API process
(except the explicit development-only ``background`` mode).
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Optional

from app.core.config import settings
from app.db.models.document import Document, DocumentProcessingStatus

logger = logging.getLogger(__name__)

_background_tasks: set[asyncio.Task] = set()


def prepare_run(document: Document, *, stage: str = "queued") -> str:
    """Mark ``document`` as queued with a new run id (caller commits)."""
    run_id = uuid.uuid4().hex
    document.processing_run_id = run_id
    document.processing_status = DocumentProcessingStatus.PENDING
    document.processing_stage = stage
    document.processing_progress = 0.0
    document.failure_reason = None
    document.last_heartbeat_at = datetime.utcnow()
    return run_id


def dispatch(document_id: int, *, file_ref: str, user_id: Optional[int], organization_id: Optional[int], run_id: str) -> bool:
    """Send the pipeline task. Returns False when it could not be queued (the reaper retries)."""
    mode = (settings.DOCUMENT_PROCESSING_MODE or "celery").strip().lower()
    if mode == "background" and settings.is_development:
        _run_in_process(document_id, file_ref, user_id, organization_id, run_id)
        return True
    try:
        from app.core.celery import safe_task_delay
        from app.workers.document_tasks import process_document_pipeline

        safe_task_delay(
            process_document_pipeline,
            document_id=document_id,
            file_path=file_ref,
            user_id=user_id,
            organization_id=organization_id,
            run_id=run_id,
        )
        return True
    except Exception as exc:
        logger.error("[Doc %s] Could not queue processing (%s); reaper will retry.", document_id, type(exc).__name__)
        return False


def _run_in_process(document_id: int, file_ref: str, user_id, organization_id, run_id: str) -> None:
    """Development-only: run the pipeline on the API event loop (no worker needed)."""
    from app.db.session import AsyncSessionLocal
    from app.services.document_pipeline import run_document_pipeline

    async def _go():
        try:
            await run_document_pipeline(
                document_id,
                file_ref,
                user_id,
                organization_id,
                session_factory=AsyncSessionLocal,
                allow_embed_fanout=False,
                run_id=run_id,
            )
        except Exception:
            logger.exception("[Doc %s] In-process pipeline failed", document_id)

    task = asyncio.get_event_loop().create_task(_go())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
