#!/bin/bash
# LexFlow container entrypoint.
#
#   LEXFLOW_PROCESS_MODE=api      FastAPI (scale horizontally)
#   LEXFLOW_PROCESS_MODE=worker   Celery worker (CELERY_QUEUES / CELERY_POOL per deployment)
#   LEXFLOW_PROCESS_MODE=beat     Celery beat scheduler (exactly ONE instance)
#   LEXFLOW_PROCESS_MODE=migrate  Run migrations and exit (release / pre-deploy step)
#   LEXFLOW_PROCESS_MODE=all      API + worker + beat via supervisord (small staging only)
set -euo pipefail

PROCESS_MODE="${LEXFLOW_PROCESS_MODE:-api}"
ENV_NAME="${ENVIRONMENT:-${APP_ENV:-production}}"
RUN_MIGRATIONS="${RUN_MIGRATIONS_ON_STARTUP:-}"
RUN_SEED="${RUN_SEED_ON_STARTUP:-}"

export PORT="${PORT:-8000}"
export UVICORN_WORKERS="${UVICORN_WORKERS:-2}"
export CELERY_LOGLEVEL="${CELERY_LOGLEVEL:-info}"
export CELERY_POOL="${CELERY_POOL:-prefork}"
export CELERY_CONCURRENCY="${CELERY_CONCURRENCY:-2}"
export CELERY_QUEUES="${CELERY_QUEUES:-default,documents,ai}"
# Trust X-Forwarded-For only from these proxy addresses. Set to '*' ONLY when the
# container is reachable exclusively through the platform's load balancer (Render,
# Fly, Kubernetes ingress); otherwise clients can spoof their IP and dodge rate limits.
export FORWARDED_ALLOW_IPS="${FORWARDED_ALLOW_IPS:-127.0.0.1}"

case "$PROCESS_MODE" in
  api|worker|beat|all|migrate) ;;
  *)
    echo "ERROR: Invalid LEXFLOW_PROCESS_MODE='$PROCESS_MODE'. Expected: api, worker, beat, all, migrate."
    exit 1
    ;;
esac

if [ "$PROCESS_MODE" = "worker" ] || [ "$PROCESS_MODE" = "beat" ]; then
  export LEXFLOW_DB_NULLPOOL=1
fi

if [ -z "${DATABASE_URL:-}" ] && [ -z "${DB_HOST:-}" ] && [ -z "${RENDER_INTERNAL_DATABASE_URL:-}" ]; then
  echo "ERROR: DATABASE_URL is not set"
  exit 1
fi

# Migrations: automatic only in development. In staging/production run the
# dedicated `migrate` mode once per release (it holds an advisory lock).
if [ -z "$RUN_MIGRATIONS" ]; then
  if [ "$ENV_NAME" = "development" ] && { [ "$PROCESS_MODE" = "api" ] || [ "$PROCESS_MODE" = "all" ]; }; then
    RUN_MIGRATIONS="true"
  else
    RUN_MIGRATIONS="false"
  fi
fi

if [ -z "$RUN_SEED" ]; then
  if [ "$ENV_NAME" = "development" ] && [ "$RUN_MIGRATIONS" = "true" ]; then
    RUN_SEED="true"
  else
    RUN_SEED="false"
  fi
fi
if [ "$ENV_NAME" = "production" ] && [ "$RUN_SEED" = "true" ]; then
  echo "ERROR: seeding is not allowed in production"
  exit 1
fi

echo "======================================================"
echo "LexFlow startup  mode=$PROCESS_MODE  env=$ENV_NAME  migrations=$RUN_MIGRATIONS  seed=$RUN_SEED"
echo "======================================================"

wait_for_tcp() {
  local name="$1" host="$2" port="$3" attempts="${4:-30}"
  echo "Waiting for $name at $host:$port ..."
  for i in $(seq 1 "$attempts"); do
    if nc -z "$host" "$port" 2>/dev/null; then
      echo "✓ $name is reachable"
      return 0
    fi
    sleep 2
  done
  echo "ERROR: $name was not reachable at $host:$port"
  exit 1
}

if [ -n "${DATABASE_URL:-}" ]; then
  PLAIN_URL=$(echo "$DATABASE_URL" | sed -E 's|^[a-z+]+://||')
  DB_HOST_PARSED=$(echo "$PLAIN_URL" | sed -E 's|^[^@]+@([^:/?]+).*|\1|')
  DB_PORT_PARSED=$(echo "$PLAIN_URL" | grep -oE '@[^/]+:[0-9]+' | grep -oE '[0-9]+$' || true)
  wait_for_tcp "PostgreSQL" "$DB_HOST_PARSED" "${DB_PORT_PARSED:-5432}" 30
fi

if [ "$PROCESS_MODE" != "migrate" ]; then
  REDIS_TARGET="${CELERY_BROKER_URL:-${REDIS_URL:-redis://redis:6379/0}}"
  REDIS_HOSTPORT=$(echo "$REDIS_TARGET" | sed -E 's|^[a-z]+://||; s|^[^@]*@||; s|/.*$||')
  REDIS_HOST="${REDIS_HOSTPORT%%:*}"
  REDIS_PORT="${REDIS_HOSTPORT##*:}"
  [ "$REDIS_HOST" = "$REDIS_PORT" ] && REDIS_PORT=6379
  wait_for_tcp "Redis" "$REDIS_HOST" "$REDIS_PORT" 30
fi

if [ "$RUN_MIGRATIONS" = "true" ] || [ "$PROCESS_MODE" = "migrate" ]; then
  PYTHONPATH=/app/backend python scripts/migrate.py
fi

if [ "$RUN_SEED" = "true" ]; then
  PYTHONPATH=/app/backend python scripts/seed.py
fi

case "$PROCESS_MODE" in
  api)
    if [ "${UVICORN_RELOAD:-false}" = "true" ]; then
      exec uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --proxy-headers \
        --forwarded-allow-ips "$FORWARDED_ALLOW_IPS" --reload --reload-dir /app/backend/app
    fi
    exec uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --workers "$UVICORN_WORKERS" \
      --proxy-headers --forwarded-allow-ips "$FORWARDED_ALLOW_IPS" \
      --timeout-graceful-shutdown 30 --no-server-header
    ;;
  worker)
    exec celery -A app.core.celery worker \
      --loglevel="$CELERY_LOGLEVEL" --pool="$CELERY_POOL" --concurrency="$CELERY_CONCURRENCY" \
      --queues="$CELERY_QUEUES" --without-gossip --without-mingle
    ;;
  beat)
    exec celery -A app.core.celery beat --loglevel="$CELERY_LOGLEVEL" --schedule=/tmp/celerybeat-schedule
    ;;
  all)
    exec supervisord -c /app/backend/supervisord.conf
    ;;
  migrate)
    echo "Migration mode complete."
    exit 0
    ;;
esac
