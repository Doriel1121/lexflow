import asyncio
import logging
import secrets
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import api_router
from app.api.v1.endpoints import files as files_endpoint
from app.api.ws.notifications import router as ws_notifications_router
from app.core.audit_middleware import AuditMiddleware
from app.core.config import production_config_errors, settings
from app.core.observability import capture_exception, configure_logging, init_sentry, request_id_var
from app.db.session import AsyncSessionLocal

configure_logging()
init_sentry("api")
logger = logging.getLogger("legalos.api")

# Refuse to boot a staging/production process with unsafe configuration.
_config_errors = production_config_errors(settings)
if _config_errors:
    raise RuntimeError("Unsafe production configuration:\n  - " + "\n  - ".join(_config_errors))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Schema changes run as a separate release step (LEXFLOW_PROCESS_MODE=migrate) and
    # scheduled jobs run under Celery beat — the API process only serves requests.
    logger.info("LexFlow API started (environment=%s)", settings.ENVIRONMENT)
    await _warn_if_rls_bypassed()
    yield
    from app.core.redis_client import close_redis

    await close_redis()


async def _warn_if_rls_bypassed() -> None:
    """Row-level security is skipped for superusers and BYPASSRLS roles: the app should
    connect as an ordinary role (migrations can use the owner/admin role)."""
    if not settings.is_production_like:
        return
    try:
        async with AsyncSessionLocal() as db:
            bypass = (
                await db.execute(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"))
            ).scalar()
        if bypass:
            logger.error(
                "Database role bypasses row-level security (superuser/BYPASSRLS). Connect the API with an "
                "ordinary application role so tenant isolation has database-level defense in depth."
            )
    except Exception as exc:
        logger.warning("RLS role check skipped: %s", type(exc).__name__)


app = FastAPI(
    title="LexFlow API",
    version=settings.RELEASE_VERSION or "1.0.0",
    description="LexFlow — legal document operating system",
    openapi_url="/openapi.json" if settings.docs_enabled else None,
    docs_url="/docs" if settings.docs_enabled else None,
    redoc_url="/redoc" if settings.docs_enabled else None,
    lifespan=lifespan,
)


# ── Request id, timing, security headers ─────────────────────────────────
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    incoming = request.headers.get("X-Request-ID", "")
    request_id = incoming if 8 <= len(incoming) <= 64 and incoming.replace("-", "").isalnum() else uuid.uuid4().hex
    request.state.request_id = request_id
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    status_code = 500
    try:
        timeout_seconds = settings.API_REQUEST_TIMEOUT_SECONDS
        if timeout_seconds and timeout_seconds > 0:
            response = await asyncio.wait_for(call_next(request), timeout=timeout_seconds)
        else:
            response = await call_next(request)
        status_code = response.status_code
    except asyncio.TimeoutError:
        status_code = 504
        response = JSONResponse(status_code=504, content={"detail": "Request timed out", "request_id": request_id})
    finally:
        duration_ms = int((time.perf_counter() - started) * 1000)
        logger.log(
            logging.WARNING if status_code >= 500 else logging.INFO,
            "api_request method=%s path=%s status=%s duration_ms=%s",
            request.method,
            request.url.path,
            status_code,
            duration_ms,
        )
        request_id_var.reset(token)

    response.headers["X-Request-ID"] = request_id
    response.headers["X-Response-Time-ms"] = str(duration_ms)
    for header, value in SECURITY_HEADERS.items():
        response.headers.setdefault(header, value)
    if settings.is_production_like:
        response.headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    if request.url.path.startswith("/v1/auth"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.add_middleware(AuditMiddleware)

from app.core.trailing_slash import TrailingSlashMiddleware  # noqa: E402

# "/v1/cases" and "/v1/cases/" are served alike: a 307 between them drops the
# Authorization header behind proxies and logged users out with "Not authenticated".
app.add_middleware(TrailingSlashMiddleware, router=app.router)


def _get_frontend_origins() -> list[str]:
    origins = [origin.strip() for origin in (settings.FRONTEND_ORIGINS or "").split(",") if origin.strip()]
    if settings.is_development:
        for origin in ["http://localhost:5173", "http://localhost:3000", "http://localhost:5174"]:
            if origin not in origins:
                origins.append(origin)
    return origins


app.add_middleware(
    CORSMiddleware,
    allow_origins=_get_frontend_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"],
    allow_headers=["Content-Type", "Authorization", "Accept", "Origin", "X-Requested-With", "X-Request-ID"],
    expose_headers=["X-Request-ID", "Retry-After", "Content-Disposition"],
    max_age=3600,
)


# ── Error handling: never leak internals ──────────────────────────────────
@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    content = {"detail": exc.detail, "request_id": getattr(request.state, "request_id", None)}
    return JSONResponse(status_code=exc.status_code, content=content, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = [
        {"loc": err.get("loc"), "msg": err.get("msg"), "type": err.get("type")}
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={"detail": errors, "request_id": getattr(request.state, "request_id", None)},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", None)
    logger.exception("unhandled_error path=%s error=%s", request.url.path, type(exc).__name__)
    capture_exception(exc)
    return JSONResponse(status_code=500, content={"detail": "Internal server error", "request_id": request_id})


# ── Routes ────────────────────────────────────────────────────────────────
app.include_router(api_router)
app.include_router(files_endpoint.router, prefix="/v1/files", tags=["files"])
app.include_router(ws_notifications_router, prefix="/v1/ws/notifications", tags=["websockets"])
# Back-compat path used by older frontend builds.
app.include_router(ws_notifications_router, prefix="/api/v1/ws/notifications", tags=["websockets"])


@app.get("/", include_in_schema=False)
async def read_root():
    return {"service": "lexflow-api", "status": "ok"}


@app.get("/healthz", include_in_schema=False)
async def healthz():
    """Liveness: the process is up. No dependency checks (never restart on a DB blip)."""
    return {"ok": True}


async def _check_db() -> dict:
    started = time.perf_counter()
    try:
        async with AsyncSessionLocal() as db:
            await asyncio.wait_for(db.execute(text("SELECT 1")), timeout=3)
        return {"ok": True, "latency_ms": int((time.perf_counter() - started) * 1000)}
    except Exception as exc:
        return {"ok": False, "latency_ms": int((time.perf_counter() - started) * 1000), "error": type(exc).__name__}


async def _check_redis() -> dict:
    started = time.perf_counter()
    try:
        from app.core.redis_client import get_redis

        client = await get_redis()
        if client is None:
            return {"ok": not settings.is_production_like, "latency_ms": 0, "error": "not_configured"}
        await asyncio.wait_for(client.ping(), timeout=2)
        return {"ok": True, "latency_ms": int((time.perf_counter() - started) * 1000)}
    except Exception as exc:
        return {"ok": False, "latency_ms": int((time.perf_counter() - started) * 1000), "error": type(exc).__name__}


@app.get("/readyz", include_in_schema=False)
async def readyz():
    """Readiness: can serve traffic (DB + Redis reachable). Use for load-balancer health checks."""
    db_status, redis_status = await asyncio.gather(_check_db(), _check_redis())
    ok = db_status["ok"] and redis_status["ok"]
    return JSONResponse(status_code=200 if ok else 503, content={"ok": ok, "db": db_status["ok"], "redis": redis_status["ok"]})


@app.get("/metrics-lite", include_in_schema=False)
async def metrics_lite(request: Request):
    """Operational snapshot (DB, Redis, queue depths, workers). Requires X-Metrics-Token;
    disabled in production when METRICS_TOKEN is not configured."""
    expected = settings.METRICS_TOKEN
    if expected:
        provided = request.headers.get("X-Metrics-Token", "")
        if not secrets.compare_digest(provided, expected):
            raise HTTPException(status_code=404, detail="Not found")
    elif settings.is_production_like:
        raise HTTPException(status_code=404, detail="Not found")

    async def check_queue_depths():
        try:
            from app.core.redis_client import get_redis

            client = await get_redis()
            if client is None:
                return {"ok": False, "queues": {}}
            queues = [q.strip() for q in settings.METRICS_CELERY_QUEUES.split(",") if q.strip()]
            depths = {q: await client.llen(q) for q in queues}
            return {"ok": True, "queues": depths, "total_depth": sum(depths.values())}
        except Exception as exc:
            return {"ok": False, "error": type(exc).__name__, "queues": {}}

    async def check_celery():
        try:
            from app.core.celery import celery_app

            ping = await asyncio.wait_for(
                asyncio.to_thread(lambda: celery_app.control.inspect(timeout=1).ping()), timeout=2
            )
            workers = sorted((ping or {}).keys())
            return {"ok": bool(workers), "workers": len(workers)}
        except Exception as exc:
            return {"ok": False, "error": type(exc).__name__, "workers": 0}

    db_status, redis_status, celery_status, queue_status = await asyncio.gather(
        _check_db(), _check_redis(), check_celery(), check_queue_depths()
    )
    overall_ok = db_status["ok"] and redis_status["ok"] and celery_status["ok"]
    return JSONResponse(
        status_code=200 if overall_ok else 503,
        content={
            "ok": overall_ok,
            "services": {"db": db_status, "redis": redis_status, "celery": celery_status, "queues": queue_status},
        },
    )
