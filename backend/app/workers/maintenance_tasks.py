"""Scheduled maintenance (run by a single `celery beat` process, executed by workers).

Each task takes a short Redis lock so overlapping schedules or duplicate beat
processes never run the same job concurrently.
"""
from __future__ import annotations

import asyncio
import logging

from celery import shared_task
from sqlalchemy import select

from app.db.session import CeleryAsyncSessionLocal

logger = logging.getLogger(__name__)


def _run(coro):
    return asyncio.run(coro)


async def _with_lock(name: str, ttl_seconds: int, coro_factory):
    from app.core.redis_client import kv

    lock_key = f"lock:job:{name}"
    try:
        store = await kv()
        acquired = await store.set(lock_key, "1", ex=ttl_seconds, nx=True)
    except Exception:
        acquired = True  # Redis down: run anyway (jobs are idempotent)
        store = None
    if not acquired:
        logger.info("job_skipped_locked name=%s", name)
        return None
    try:
        return await coro_factory()
    finally:
        if store is not None:
            try:
                await store.delete(lock_key)
            except Exception:
                pass
        # Fresh event loop per task: drop the cached client bound to this loop.
        from app.core.redis_client import close_redis

        await close_redis()


@shared_task(name="app.workers.maintenance_tasks.reap_stuck_documents_task")
def reap_stuck_documents_task():
    from app.services.document_reaper import reap_stuck_documents

    return _run(_with_lock("reaper", 240, lambda: reap_stuck_documents(CeleryAsyncSessionLocal)))


@shared_task(name="app.workers.maintenance_tasks.aggregate_system_analytics_task")
def aggregate_system_analytics_task():
    from app.services.system_analytics import run_daily_aggregation

    return _run(_with_lock("analytics", 840, run_daily_aggregation))


@shared_task(name="app.workers.maintenance_tasks.purge_deleted_documents_task")
def purge_deleted_documents_task(batch_size: int = 500):
    """Retry deletion of stored objects whose document rows were already removed."""

    async def _purge():
        from app.db.models.document import StorageDeletion
        from app.services.storage import storage_service

        deleted = 0
        async with CeleryAsyncSessionLocal() as db:
            res = await db.execute(
                select(StorageDeletion)
                .where(StorageDeletion.attempts < 20)
                .order_by(StorageDeletion.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
            for item in res.scalars().all():
                if await storage_service.delete(item.storage_key):
                    await db.delete(item)
                    deleted += 1
                else:
                    item.attempts = (item.attempts or 0) + 1
                    item.last_error = "delete_failed"
            await db.commit()
        if deleted:
            logger.info("storage_purge deleted=%d", deleted)
        return {"deleted": deleted}

    return _run(_with_lock("storage-purge", 3000, _purge))


@shared_task(name="app.workers.maintenance_tasks.check_deadline_alerts_task")
def check_deadline_alerts_task():
    """Escalating deadline alerts (7/3/1 days, overdue) for confirmed deadlines."""
    from app.services.alert_engine import alert_engine

    async def _check():
        async with CeleryAsyncSessionLocal() as db:
            return await alert_engine.check_deadlines(db)

    return _run(_with_lock("deadline-alerts", 1500, _check))


@shared_task(name="app.workers.maintenance_tasks.reembed_chunks_task", bind=True)
def reembed_chunks_task(self, organization_id: int | None = None, batch_size: int = 200):
    """Re-embed chunks produced by a different (or no) embedding model.

    Run after changing the embedding provider/model: vectors from different models are
    not comparable, so the index must be rebuilt rather than mixed. Processes one batch,
    then re-queues itself until nothing stale remains.
    """
    from sqlalchemy import or_, update

    from app.db.models.document import DocumentChunk
    from app.services.llm import current_embedding_model, llm_service

    async def _reembed():
        model = current_embedding_model()
        async with CeleryAsyncSessionLocal() as db:
            query = select(DocumentChunk.id, DocumentChunk.text_content, DocumentChunk.organization_id).where(
                or_(DocumentChunk.embedding_model.is_(None), DocumentChunk.embedding_model != model)
            )
            if organization_id is not None:
                query = query.where(DocumentChunk.organization_id == organization_id)
            rows = (await db.execute(query.order_by(DocumentChunk.id).limit(batch_size))).all()
            if not rows:
                return {"reembedded": 0, "done": True}
            vectors = await llm_service.generate_embeddings(
                [r.text_content or "" for r in rows],
                db=db,
                organization_id=organization_id,
                task_type="embedding.reembed",
            )
            updated = 0
            for row, vector in zip(rows, vectors):
                if vector is None:
                    continue
                await db.execute(
                    update(DocumentChunk)
                    .where(DocumentChunk.id == row.id)
                    .values(embedding=vector, embedding_model=model)
                )
                updated += 1
            await db.commit()
        return {"reembedded": updated, "done": False, "failed": len(rows) - updated}

    result = _run(_reembed())
    if not result.get("done") and result.get("reembedded"):
        reembed_chunks_task.apply_async(kwargs={"organization_id": organization_id, "batch_size": batch_size}, countdown=1)
    return result
