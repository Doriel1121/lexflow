"""
Document Processing Pipeline - Sequential Architecture
=======================================================

Architecture Decision: Single Sequential Task
---------------------------------------------
Previous approach used Celery chord/group (parallel map/reduce).
Problem: When tasks hit API rate limits and retry (via autoretry_for),
Celery's chord completion counter gets confused — it waits for exact 
task completions but retries are counted differently, causing deadlocks.

Solution: Single `process_document_pipeline` Celery task that runs
all phases sequentially with inline retry loops. This is:
- Reliable: no chord deadlocks
- Observable: progress updates at every step
- Recoverable: each chunk retries independently up to 15 times

Changes from previous version:
- Redis pub/sub for real-time WebSocket notifications (no DB polling)
- Batched embedding tasks (EMBEDDING_BATCH_SIZE chunks per task)
- Atomic completion detection to prevent race conditions
- asyncio.sleep instead of time.sleep to avoid blocking workers
"""

import asyncio
import logging
import random
from datetime import datetime
from celery import shared_task
from app.db.session import CeleryAsyncSessionLocal
from app.crud.document import document_crud
from app.db.models.document import DocumentProcessingStatus, DocumentChunk, Document
from app.services.llm import llm_service
from app.services.ai_utils import valid_embedding
from app.services.document_pipeline import run_document_pipeline
from app.services.processing_telemetry import emit_stage, record_processing_error
from sqlalchemy import select, update

logger = logging.getLogger(__name__)


def run_async(coro):
    """Run an async coroutine inside a synchronous Celery task."""
    return asyncio.run(coro)


# ── Batched embedding task ────────────────────────────────────────────────

@shared_task(bind=True, max_retries=8)
def embed_chunk_batch_task(self, document_id: int, chunk_ids: list[int], run_id: str | None = None):
    """Generate embeddings for a BATCH of chunks and update document progress.
    Batches from a superseded run (the document was re-processed) are ignored, so
    they can never advance the new run's counters.

    Any failure (provider 429, transient network error, DB hiccup, unexpected bug)
    re-queues the batch with exponential backoff instead of recording its chunks as
    failed. Only the final attempt gives up, and it still counts the chunks as processed
    (failed), so the document always finishes (as "partial") instead of stalling with
    its progress counter short of the total.
    """
    from app.core.ai_provider import AIRateLimited, AITransientError

    final_attempt = self.request.retries >= (self.max_retries or 0)

    async def _touch_heartbeat():
        # Keep the reaper from treating a document as stuck while its batches back off.
        async with CeleryAsyncSessionLocal() as db:
            await db.execute(
                update(Document).where(Document.id == document_id).values(last_heartbeat_at=datetime.utcnow())
            )
            await db.commit()

    try:
        run_async(_embed_batch(document_id, chunk_ids, run_id, raise_transient=not final_attempt))
        return
    except (AIRateLimited, AITransientError, asyncio.TimeoutError) as exc:
        reason: Exception = exc
    except Exception as exc:
        if final_attempt:
            logger.exception(
                "[Doc %s] Embedding batch failed permanently; counting %s chunks as failed.",
                document_id, len(chunk_ids),
            )
            run_async(_embed_batch(document_id, chunk_ids, run_id, raise_transient=False, give_up=True))
            return
        reason = exc

    countdown = min(300, 15 * (2 ** self.request.retries)) + random.uniform(0, 10)
    logger.warning(
        "[Doc %s] Embedding batch hit %s; retry %s/%s in %.0fs.",
        document_id, type(reason).__name__, self.request.retries + 1, self.max_retries, countdown,
    )
    try:
        run_async(_touch_heartbeat())
    except Exception:
        pass
    raise self.retry(exc=reason, countdown=countdown)


async def _embed_batch(
    document_id: int,
    chunk_ids: list[int],
    run_id: str | None,
    *,
    raise_transient: bool,
    give_up: bool = False,
):
    """Embed one batch and advance the document's counters. ``give_up`` skips the provider
    call and records the batch as failed (used after the last retry)."""
    async def _run():
        if not chunk_ids:
            return

        async with CeleryAsyncSessionLocal() as db:
            current = await db.execute(select(Document.processing_run_id).where(Document.id == document_id))
            current_run = current.scalar_one_or_none()
            if run_id and current_run and current_run != run_id:
                logger.info("[Doc %s] Ignoring embedding batch from superseded run.", document_id)
                return

        async with CeleryAsyncSessionLocal() as db:
            # Load chunks in one query, then preserve original order.
            res = await db.execute(
                select(DocumentChunk).where(DocumentChunk.id.in_(chunk_ids))
            )
            found = {c.id: c for c in res.scalars().all()}
            ordered_chunks = [found.get(cid) for cid in chunk_ids]

            missing_count = sum(1 for c in ordered_chunks if c is None)
            if missing_count:
                logger.warning(
                    f"[Doc {document_id}] Missing {missing_count}/{len(chunk_ids)} chunks; counting as processed to avoid stalling."
                )

            doc = await document_crud.get(db, document_id)
            organization_id = doc.organization_id if doc else None

            texts: list[str] = [
                (c.text_content if c else "") for c in ordered_chunks
            ]
            if give_up:
                vectors = [None for _ in texts]
            else:
                vectors = await llm_service.generate_embeddings(
                    texts,
                    db=db,
                    organization_id=organization_id,
                    task_type="embedding.document_chunk_batch",
                    raise_transient=raise_transient,
                )

            from app.services.llm import current_embedding_model

            model_name = current_embedding_model()
            failed_in_batch = 0
            for chunk, vector in zip(ordered_chunks, vectors):
                if not chunk:
                    continue
                if valid_embedding(vector):
                    chunk.embedding = vector
                    chunk.embedding_model = model_name
                else:
                    failed_in_batch += 1

            if doc and (failed_in_batch or missing_count):
                doc.embedding_failed_count = (doc.embedding_failed_count or 0) + (
                    failed_in_batch + missing_count
                )
                health = dict(doc.ai_health or {})
                health["embedding"] = "partial"
                doc.ai_health = health

            await db.commit()

            # IMPORTANT: Even failed/invalid embeddings must advance `processed_chunks`
            # or the document can get stuck in "embedding" forever.
            await db.execute(
                update(Document)
                .where(Document.id == document_id)
                .values(
                    processed_chunks=Document.processed_chunks + len(chunk_ids),
                    last_heartbeat_at=datetime.utcnow(),
                )
            )
            await db.commit()

            # Update progress based on processed_chunks.
            doc = await document_crud.get(db, document_id)
            if doc:
                total = max(doc.total_chunks or 0, 1)
                processed = doc.processed_chunks or 0
                doc.processing_stage = "embedding"
                doc.processing_progress = round(57.0 + (processed / total) * 38.0, 1)
                await db.commit()

        # ── Atomic completion check ───────────────────────────────────
        # Exactly one batch flips the stage to "finalizing" (conditional UPDATE), then
        # runs the shared finalize step (status, partial/complete, notification).
        async with CeleryAsyncSessionLocal() as db:
            conditions = [
                Document.id == document_id,
                Document.processed_chunks >= Document.total_chunks,
                Document.total_chunks > 0,
                Document.processing_status != DocumentProcessingStatus.COMPLETED,
                Document.processing_stage != "finalizing",
            ]
            if run_id:
                conditions.append(Document.processing_run_id == run_id)
            result = await db.execute(update(Document).where(*conditions).values(processing_stage="finalizing"))
            await db.commit()
            won = result.rowcount > 0
            org_res = await db.execute(select(Document.organization_id).where(Document.id == document_id))
            organization_id = org_res.scalar_one_or_none()

        if won:
            from app.services.document_pipeline import _finalize_document

            logger.info(f"[Doc {document_id}] All embedding batches done; finalizing.")
            await _finalize_document(document_id, organization_id, CeleryAsyncSessionLocal)
            emit_stage(
                document_id=document_id,
                organization_id=organization_id,
                stage="embedding_batch_complete",
                duration_ms=0,
                status="ok",
            )

    await _run()


# Keep backward-compatible single-chunk task (delegates to batch)
@shared_task(bind=True)
def embed_chunk_task(self, document_id: int, chunk_id: int):
    """Legacy single-chunk task — delegates to batch task."""
    embed_chunk_batch_task.delay(document_id, [chunk_id])


@shared_task(bind=True, max_retries=2, default_retry_delay=60)
def process_document_pipeline(
    self,
    document_id: int,
    file_path: str,
    user_id: int | None,
    organization_id: int | None,
    run_id: str | None = None,
):
    """Entry point for document processing. Idempotent per ``run_id``: redelivered or
    duplicate messages for the same run are skipped by the pipeline's claim step.
    Unexpected errors are retried (bounded by documents.processing_attempts)."""
    import random

    from app.services.fairness import acquire_slot, release_slot

    effective_run = run_id or f"legacy-{document_id}"
    if not acquire_slot(organization_id, effective_run):
        # Firm at its concurrency cap: re-queue (not a retry/attempt) so other firms proceed.
        process_document_pipeline.apply_async(
            kwargs={
                "document_id": document_id,
                "file_path": file_path,
                "user_id": user_id,
                "organization_id": organization_id,
                "run_id": run_id,
            },
            countdown=random.randint(15, 45),
        )
        logger.info("[Doc %s] Firm %s at concurrency cap; re-queued.", document_id, organization_id)
        return
    logger.info(f"[Doc {document_id}] Pipeline started.")

    def _queue_embed_batch(doc_id: int, batch_ids: list[int]) -> None:
        from app.core.celery import safe_task_delay
        safe_task_delay(embed_chunk_batch_task, document_id=doc_id, chunk_ids=batch_ids, run_id=run_id)

    async def _run():
        await run_document_pipeline(
            document_id,
            file_path,
            user_id,
            organization_id,
            session_factory=CeleryAsyncSessionLocal,
            allow_embed_fanout=True,
            queue_embed_batch=_queue_embed_batch,
            run_id=run_id,
        )
    try:
        run_async(_run())
        release_slot(organization_id, effective_run)
    except Exception as exc:
        release_slot(organization_id, effective_run)
        try:
            asyncio.run(_log_top_level_failure(document_id, exc))
        except Exception:
            pass
        if self.request.retries < self.max_retries:
            # Re-run the same run id; the claim step allows it because the doc is not COMPLETED.
            raise self.retry(exc=exc, countdown=60 * (self.request.retries + 1))
        asyncio.run(_mark_failed_final(document_id, run_id, exc))


async def _mark_failed_final(document_id: int, run_id: str | None, exc: Exception) -> None:
    async with CeleryAsyncSessionLocal() as db:
        conditions = [Document.id == document_id]
        if run_id:
            conditions.append(Document.processing_run_id == run_id)
        await db.execute(
            update(Document)
            .where(*conditions)
            .values(
                processing_status=DocumentProcessingStatus.FAILED,
                processing_stage="failed",
                failure_reason=f"processing_error:{type(exc).__name__}",
            )
        )
        await db.commit()


async def _log_top_level_failure(document_id: int, exc: Exception) -> None:
    """Capture any pipeline failures that escape the main _run coroutine."""
    async with CeleryAsyncSessionLocal() as db:
        doc = await document_crud.get(db, document_id)
        org_id = doc.organization_id if doc else None
        await record_processing_error(
            db,
            document_id=document_id,
            organization_id=org_id,
            stage="top_level",
            error=exc,
        )
