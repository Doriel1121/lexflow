import os
import sys

# Must run before any app module imports the DB layer: Celery tasks use asyncio.run()
# (a new event loop per task), so worker DB engines must not pool connections.
# Only for the Celery CLI (worker/beat) — the API imports this module too.
if os.path.basename(sys.argv[0] if sys.argv else "").startswith("celery") or {"worker", "beat"} & set(sys.argv[1:3]):
    os.environ.setdefault("LEXFLOW_DB_NULLPOOL", "1")
    if sys.platform == "win32":
        # Local Windows development runs the worker with --pool=threads, and each thread
        # runs its own event loop. The default proactor loop breaks under that load
        # (InvalidStateError in _poll, sockets that never complete), losing tasks.
        # The selector loop is stable for this workload; Linux/production is unaffected.
        import asyncio

        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import logging  # noqa: E402
import time  # noqa: E402

from celery import Celery  # noqa: E402
from celery.schedules import crontab  # noqa: E402
from celery.signals import (  # noqa: E402
    before_task_publish,
    task_failure,
    task_postrun,
    task_prerun,
    task_retry,
    worker_process_init,
)

from app.core.observability import configure_logging, init_sentry, request_id_var  # noqa: E402

logger = logging.getLogger(__name__)
worker_logger = logging.getLogger("legalos.worker")
_task_started_at: dict[str, float] = {}

REDIS_URL = os.getenv("CELERY_BROKER_URL") or os.getenv("REDIS_URL", "redis://redis:6379/0")
RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND") or REDIS_URL

celery_app = Celery(
    "documents_worker",
    broker=REDIS_URL,
    backend=RESULT_BACKEND,
    include=[
        "app.workers.document_tasks",
        "app.workers.workflow_tasks",
        "app.workers.maintenance_tasks",
    ],
)

# Longest legitimate task (very large scanned PDF) must finish within the broker
# visibility timeout, otherwise Redis redelivers it while it is still running.
_TASK_HARD_LIMIT = int(os.getenv("CELERY_TASK_TIME_LIMIT", "3600"))
_VISIBILITY_TIMEOUT = max(_TASK_HARD_LIMIT + 600, int(os.getenv("CELERY_VISIBILITY_TIMEOUT", "0") or 0))

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    # ── Delivery guarantees ────────────────────────────────────────────
    # Ack only after the task finishes, and requeue if the worker process dies
    # (OOM, deploy, crash). Tasks are idempotent, so redelivery is safe.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_transport_options={"visibility_timeout": _VISIBILITY_TIMEOUT},
    result_backend_transport_options={"visibility_timeout": _VISIBILITY_TIMEOUT},
    result_expires=60 * 60 * 24,
    task_time_limit=_TASK_HARD_LIMIT,
    task_soft_time_limit=max(60, _TASK_HARD_LIMIT - 120),
    broker_connection_retry_on_startup=True,
    broker_connection_retry=True,
    broker_connection_max_retries=10,
    worker_max_tasks_per_child=int(os.getenv("CELERY_MAX_TASKS_PER_CHILD", "200")),
    # ── Queues ─────────────────────────────────────────────────────────
    # documents: OCR/parsing (CPU-bound → prefork worker)
    # ai:        LLM + embedding calls (I/O-bound → threads worker, higher concurrency)
    # default:   maintenance / scheduled jobs
    task_default_queue="default",
    task_routes={
        "app.workers.document_tasks.process_document_pipeline": {"queue": "documents"},
        "app.workers.document_tasks.embed_chunk_batch_task": {"queue": "ai"},
        "app.workers.document_tasks.embed_chunk_task": {"queue": "ai"},
        "app.workers.workflow_tasks.*": {"queue": "ai"},
        "app.workers.maintenance_tasks.*": {"queue": "default"},
    },
    # ── Scheduled jobs (run ONE `celery beat` process) ─────────────────
    beat_schedule={
        "reap-stuck-documents": {
            "task": "app.workers.maintenance_tasks.reap_stuck_documents_task",
            "schedule": 300.0,
        },
        "aggregate-system-analytics": {
            "task": "app.workers.maintenance_tasks.aggregate_system_analytics_task",
            "schedule": 900.0,
        },
        "deadline-alerts": {
            "task": "app.workers.maintenance_tasks.check_deadline_alerts_task",
            "schedule": crontab(minute=5),  # hourly
        },
        "purge-deleted-documents": {
            "task": "app.workers.maintenance_tasks.purge_deleted_documents_task",
            "schedule": crontab(minute=17, hour="*/1"),
        },
    },
)


@worker_process_init.connect
def _init_worker_process(**_kwargs):
    configure_logging()
    init_sentry("worker")


configure_logging()


def safe_task_delay(task, *args, **kwargs):
    """Queue a Celery task, retrying briefly if the broker is momentarily unavailable."""
    max_retries = 3
    for attempt in range(max_retries):
        try:
            return task.delay(*args, **kwargs)
        except Exception as e:
            logger.warning("Failed to queue task (attempt %s/%s): %s", attempt + 1, max_retries, type(e).__name__)
            if attempt < max_retries - 1:
                time.sleep(0.5 * (attempt + 1))
            else:
                raise


# ── Request-id propagation: API request → task headers → worker logs ─────
@before_task_publish.connect
def _attach_request_id(headers=None, **_extra):
    request_id = request_id_var.get()
    if headers is not None and request_id and "lexflow_request_id" not in headers:
        headers["lexflow_request_id"] = request_id


def _extract_document_id(args, kwargs):
    if kwargs and "document_id" in kwargs:
        return kwargs.get("document_id")
    if args:
        first = args[0]
        if isinstance(first, int):
            return first
    return None


@task_prerun.connect
def log_task_start(sender=None, task_id=None, task=None, args=None, kwargs=None, **_extra):
    request = getattr(task, "request", None)
    request_id = None
    if request is not None:
        request_id = getattr(request, "lexflow_request_id", None) or (getattr(request, "headers", None) or {}).get(
            "lexflow_request_id"
        )
    request_id_var.set(request_id or (f"task-{task_id[:8]}" if task_id else None))
    if task_id:
        _task_started_at[task_id] = time.perf_counter()
    worker_logger.info(
        "celery_task_start task_id=%s task=%s document_id=%s",
        task_id,
        getattr(sender, "name", None),
        _extract_document_id(args or (), kwargs or {}),
    )


@task_postrun.connect
def log_task_finish(sender=None, task_id=None, task=None, args=None, kwargs=None, state=None, retval=None, **_extra):
    started = _task_started_at.pop(task_id, None) if task_id else None
    duration_ms = int((time.perf_counter() - started) * 1000) if started else None
    worker_logger.info(
        "celery_task_finish task_id=%s task=%s state=%s duration_ms=%s document_id=%s",
        task_id,
        getattr(sender, "name", None),
        state,
        duration_ms,
        _extract_document_id(args or (), kwargs or {}),
    )
    request_id_var.set(None)


@task_failure.connect
def log_task_failure(sender=None, task_id=None, exception=None, args=None, kwargs=None, **_extra):
    worker_logger.warning(
        "celery_task_failure task_id=%s task=%s error_class=%s document_id=%s",
        task_id,
        getattr(sender, "name", None),
        type(exception).__name__ if exception else None,
        _extract_document_id(args or (), kwargs or {}),
    )


@task_retry.connect
def log_task_retry(sender=None, request=None, reason=None, **_extra):
    worker_logger.warning(
        "celery_task_retry task_id=%s task=%s reason=%s",
        getattr(request, "id", None),
        getattr(sender, "name", None),
        type(reason).__name__ if reason else None,
    )
