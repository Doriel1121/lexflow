# ============================================================
# LexFlow backend image (API / worker / beat / migrate)
# Build context: ./backend   (the root Dockerfile builds the same image from the repo root)
# ============================================================

# ── Stage 1: dependency builder ──────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends gcc libpq-dev build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip && \
    pip install --no-cache-dir --prefix=/install -r requirements.txt

# ── Stage 2: runtime ─────────────────────────────────────────
FROM python:3.11-slim AS runtime

LABEL org.opencontainers.image.title="lexflow-backend"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# OCR (Hebrew + English), PDF rendering, a Hebrew-capable font for court PDFs,
# Postgres client libs, health probes
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-heb tesseract-ocr-eng \
    fonts-dejavu-core \
    poppler-utils libpq5 curl netcat-openbsd supervisor tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local
RUN python -m spacy download en_core_web_sm

# Unprivileged runtime user
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --home /app app

WORKDIR /app/backend
COPY --chown=app:app . .
COPY --chown=app:app entrypoint.sh /entrypoint.sh
RUN sed -i 's/\r$//' /entrypoint.sh && chmod +x /entrypoint.sh \
    && mkdir -p /app/backend/uploads /tmp/lexflow_processing \
    && chown -R app:app /app/backend/uploads /tmp/lexflow_processing \
    # Never ship one-off maintenance/debug scripts that mutate tenant data
    && rm -f /app/backend/scripts/reset_db_keep_admin.py /app/backend/fix_db.py

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://localhost:${PORT:-8000}/healthz || exit 1

ENTRYPOINT ["/entrypoint.sh"]
CMD []
