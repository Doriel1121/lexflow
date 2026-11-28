"""Logging, request correlation and error reporting.

* ``request_id_var`` carries the current request id; API middleware sets it and
  Celery tasks restore it from the task headers, so one id follows a document
  from upload through every processing stage.
* ``configure_logging`` installs a text or JSON formatter (LOG_FORMAT) that
  includes the request id.
* ``init_sentry`` enables Sentry when SENTRY_DSN is set and ``sentry-sdk`` is
  installed. Default PII sending is off: document text and prompts must never
  leave via error reports.
"""
from __future__ import annotations

import contextvars
import json
import logging
import sys
from datetime import datetime, timezone
from typing import Optional

from app.core.config import settings

request_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("request_id", default=None)

_configured = False


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get() or "-"
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", None),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging() -> None:
    global _configured
    if _configured:
        return
    level = getattr(logging, (settings.LOG_LEVEL or "INFO").upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_RequestIdFilter())
    if (settings.LOG_FORMAT or "text").lower() == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:[%(request_id)s] %(message)s"))

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # Named loggers that previously installed their own handlers now propagate to root.
    for name in ("legalos.api", "legalos.worker"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True
    # Quiet noisy libraries.
    for noisy in ("httpx", "httpcore", "botocore", "boto3", "urllib3", "s3transfer"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True


def init_sentry(component: str) -> bool:
    if not settings.SENTRY_DSN:
        return False
    try:
        import sentry_sdk
    except ImportError:
        logging.getLogger(__name__).warning("SENTRY_DSN is set but sentry-sdk is not installed.")
        return False

    def _scrub(event, _hint):
        # Never ship request bodies (may contain document text) or cookies.
        request = event.get("request") or {}
        request.pop("data", None)
        request.pop("cookies", None)
        headers = request.get("headers") or {}
        for key in list(headers):
            if key.lower() in {"authorization", "cookie", "x-metrics-token"}:
                headers[key] = "[redacted]"
        return event

    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.ENVIRONMENT,
        release=settings.RELEASE_VERSION or None,
        traces_sample_rate=settings.SENTRY_TRACES_SAMPLE_RATE,
        send_default_pii=False,
        before_send=_scrub,
    )
    sentry_sdk.set_tag("component", component)
    return True


def capture_exception(exc: BaseException) -> None:
    try:
        import sentry_sdk

        sentry_sdk.capture_exception(exc)
    except Exception:
        pass
