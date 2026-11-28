# ============================================================
# Root Dockerfile — same image as backend/Dockerfile, built from the repo root
# (PaaS platforms such as Render look for a Dockerfile at the root).
# Keep this file in sync with backend/Dockerfile.
# ============================================================

FROM python:3.11-slim AS builder
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends gcc libpq-dev build-essential \
    && rm -rf /var/lib/apt/lists/*
COPY backend/requirements.txt .
RUN pip install --upgrade pip && \
    pip install --no-cache-dir --prefix=/install -r requirements.txt

FROM python:3.11-slim AS runtime
LABEL org.opencontainers.image.title="lexflow-backend"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-heb tesseract-ocr-eng \
    fonts-dejavu-core \
    poppler-utils libpq5 curl netcat-openbsd supervisor tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local
RUN python -m spacy download en_core_web_sm
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --home /app app

WORKDIR /app/backend
COPY --chown=app:app backend/ .
COPY --chown=app:app backend/entrypoint.sh /entrypoint.sh
RUN sed -i 's/\r$//' /entrypoint.sh && chmod +x /entrypoint.sh \
    && mkdir -p /app/backend/uploads /tmp/lexflow_processing \
    && chown -R app:app /app/backend/uploads /tmp/lexflow_processing \
    && rm -f /app/backend/scripts/reset_db_keep_admin.py /app/backend/fix_db.py

USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://localhost:${PORT:-8000}/healthz || exit 1
ENTRYPOINT ["/entrypoint.sh"]
CMD []
