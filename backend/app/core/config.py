from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    # Primary DB URL (prefer this)
    DATABASE_URL: str = ""
    # Render-provided URLs (optional; used if DATABASE_URL is empty)
    RENDER_INTERNAL_DATABASE_URL: str | None = None
    RENDER_EXTERNAL_DATABASE_URL: str | None = None
    # Render-provided components (optional)
    RENDER_DB_HOST: str | None = None
    RENDER_DB_PORT: int | None = None
    RENDER_DB_USER: str | None = None
    RENDER_DB_PASSWORD: str | None = None
    RENDER_DB_NAME: str | None = None
    # Component parts fallback (optional)
    DB_HOST: str | None = None
    DB_PORT: int | None = None
    DB_USER: str | None = None
    DB_PASSWORD: str | None = None
    DB_NAME: str | None = None
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 14  # 14 days
    FRONTEND_ORIGINS: str = "http://localhost:5173"
    # Public URL of the SPA (used in emails / OAuth redirects). Defaults to first FRONTEND_ORIGINS entry.
    FRONTEND_URL: str = ""
    # Public URL of this API (used for OAuth redirect URIs and signed local-file URLs).
    PUBLIC_API_URL: str = "http://localhost:8000"
    # "development" | "test" | "staging" | "production".
    # Defaults to production so a missing variable never silently enables dev-only behaviour.
    ENVIRONMENT: str = "production"
    # Back-compat env var (only used when ENVIRONMENT is not set explicitly)
    APP_ENV: str | None = None

    # Unsafe / dev-only switches — all must be off in production (enforced at boot).
    ENABLE_DEV_LOGIN: bool = False
    # API docs (/docs, /redoc, /openapi.json). None = enabled outside production.
    DOCS_ENABLED: bool | None = None
    # If set, /metrics-lite requires header `X-Metrics-Token: <value>`; in production it is disabled when unset.
    METRICS_TOKEN: str = ""

    # Database pool / connection tuning
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_RECYCLE_SECONDS: int = 1800
    DB_STATEMENT_TIMEOUT_MS: int = 60000
    # "require" | "disable" | "auto" (auto = require in staging/production)
    DB_SSL_MODE: str = "auto"
    # Set true when connecting through PgBouncer in transaction mode.
    DB_PGBOUNCER: bool = False
    # Apply the tenant context (app.org_id) for Postgres row-level security.
    DB_RLS_CONTEXT: bool = True

    # Fairness: max documents processed concurrently per firm, and max queued+processing
    # documents per firm before uploads get 429.
    ORG_MAX_CONCURRENT_DOCUMENTS: int = 3
    ORG_MAX_DOCUMENT_BACKLOG: int = 2000

    # Microsoft Entra ID (Azure AD) sign-in: "organizations" (work accounts), "common", or a tenant id.
    MICROSOFT_TENANT: str = "organizations"

    # Auth / session
    # Refresh-cookie SameSite: "" = auto ("lax" in dev, "none" when SPA and API are on different sites).
    COOKIE_SAMESITE: str = ""
    COOKIE_DOMAIN: str = ""
    PASSWORD_RESET_TOKEN_MINUTES: int = 30
    # A just-rotated refresh token is still accepted for this many seconds (concurrent tabs).
    REFRESH_REUSE_GRACE_SECONDS: int = 20
    INVITE_TOKEN_DAYS: int = 7
    WS_TICKET_TTL_SECONDS: int = 60
    SIGNED_URL_TTL_SECONDS: int = 300
    TERMS_VERSION: str = "2026-11"
    RATE_LIMIT_REGISTER_PER_HOUR: int = 10
    RATE_LIMIT_PASSWORD_RESET_PER_HOUR: int = 5
    RATE_LIMIT_ASK_AI_PER_MINUTE: int = 30
    LOGIN_LOCKOUT_THRESHOLD: int = 10
    LOGIN_LOCKOUT_MINUTES: int = 15

    # Outbound email (password reset, invitations). Without SMTP_HOST, emails are logged in dev only.
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_USE_TLS: bool = True
    EMAIL_FROM: str = "LexFlow <no-reply@localhost>"

    # Uploads
    MAX_UPLOAD_MB: int = 20

    # Observability
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.0
    LOG_FORMAT: str = "text"  # "text" | "json"
    LOG_LEVEL: str = "INFO"
    RELEASE_VERSION: str = ""
    
    # OAuth
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    MICROSOFT_CLIENT_ID: str = ""
    MICROSOFT_CLIENT_SECRET: str = ""

    # Risk APIs
    OPENSANCTIONS_API_KEY: str = ""

    # Document processing flow control
    # "auto" = choose based on file size, "celery" = always queue Celery, "background" = always BackgroundTask
    DOCUMENT_PROCESSING_MODE: str = "auto"
    # If mode="auto", files >= this size (MB) use Celery, otherwise BackgroundTask
    DOCUMENT_PROCESSING_CELERY_MIN_MB: int = 10
    # Hard cutoff for total processing time (seconds). When exceeded, finish without AI.
    DOCUMENT_MAX_PROCESSING_SECONDS: int = 3600

    # AI tag filtering
    AI_TAG_MIN_CONFIDENCE: float = 0.55
    AI_TAG_MAX_PER_DOCUMENT: int = 8

    # Embedding fan-out (Celery only)
    DOCUMENT_EMBEDDING_FANOUT: bool = True

    # Feature flags
    LEGAL_WORKFLOWS_ENABLED: bool = False
    # Court filing packages (נט המשפט): the per-file upload cap. The Judiciary's current
    # guide allows 70 MB, but many filing forms still enforce 30 MB — keep the safe default
    # unless the firm's forms are confirmed. Packages are split into volumes under this cap.
    NET_HAMISHPAT_MAX_FILE_MB: int = 30
    # Hebrew-capable TTF for court PDFs (optional; common Windows/Linux fonts are found
    # automatically — the Docker images install DejaVu).
    LEGAL_PDF_FONT_PATH: str = ""
    LEGAL_PDF_FONT_BOLD_PATH: str = ""
    # LexFlow Connector for נט המשפט (browser extension in the lawyer's own session).
    # Kill switch: off → every Connector endpoint answers 503 and the extension falls back to manual.
    NETLAW_CONNECTOR_ENABLED: bool = True
    # Optional override for the versioned site adapter (default: app/connectors/netlaw_adapter.json).
    NETLAW_ADAPTER_PATH: str = ""

    # AI provider routing
    # Backwards compatible default: if task-specific providers are empty, use AI_PROVIDER.
    AI_PROVIDER: str = "gemini"
    AI_READER_PROVIDER: str = ""
    AI_DRAFTING_PROVIDER: str = ""
    AI_EMBEDDING_PROVIDER: str = ""
    AI_FALLBACK_PROVIDER: str = ""
    # Optional policy-level overrides. Empty values fall back to task-level routing above.
    AI_LEGAL_REASONING_PROVIDER: str = ""
    AI_LEGAL_DRAFTING_PROVIDER: str = ""
    AI_LONG_CONTEXT_PROVIDER: str = ""
    AI_DOCUMENT_ANALYSIS_PROVIDER: str = ""
    AI_CLASSIFICATION_PROVIDER: str = ""
    AI_LOW_RISK_PROVIDER: str = ""
    # Optional JSON pricing map used for telemetry cost estimates.
    # Shape:
    # {"gemini":{"gemini-2.0-flash":{"input_per_1m":0.1,"output_per_1m":0.4}}}
    # Supports provider/model wildcards via "*". Missing prices are treated as unknown/0.
    AI_COST_PRICING_JSON: str = "{}"
    # OCR tuning. Lower DPI reduces memory on small Render instances.
    OCR_DPI: int = 200
    TESSERACT_LANGUAGES: str = "heb+eng"

    # AI analysis timeout (seconds)
    AI_ANALYSIS_TIMEOUT_SECONDS: int = 120
    # Ask AI endpoint timeout budget (seconds). Keeps requests from hanging behind provider retries.
    ASK_AI_TIMEOUT_SECONDS: int = 45
    # How much document text Ask AI sends to the model, in characters (~2.5-3 chars per
    # token for Hebrew). Specific questions get the first budget; broad ones
    # (summaries, obligations, "what does X get") the second. Too little context is what
    # makes answers partial on long agreements.
    ASK_AI_CONTEXT_CHARS: int = 30000
    ASK_AI_BROAD_CONTEXT_CHARS: int = 60000
    # Above this character count, use per-chunk analysis + merge (sequential, no Celery chord)
    AI_LONG_DOCUMENT_THRESHOLD_CHARS: int = 25000
    # Long documents are analysed in sections: consecutive ~2k-char chunks are grouped
    # into windows of about this many characters, so a 150-page document takes ~30 LLM
    # calls instead of ~250 while still covering every page.
    AI_CHUNK_ANALYSIS_WINDOW_CHARS: int = 12000
    # Optional cap on section-level LLM calls per document. 0 = analyse the whole
    # document (cost is still bounded by the firm's AI quota). When a cap applies, the
    # opening, the closing and the sections densest in dates/money/deadlines are kept.
    AI_CHUNK_ANALYSIS_MAX_CHUNKS: int = 0
    # Per-chunk LLM timeout (seconds)
    AI_CHUNK_ANALYSIS_TIMEOUT_SECONDS: int = 90
    # Chunked analysis concurrency (bounded; helps large docs finish faster)
    AI_CHUNK_ANALYSIS_CONCURRENCY: int = 3

    # Reaper: mark stuck docs as completed_without_ai after this many minutes
    DOCUMENT_STUCK_MINUTES: int = 30

    # Redis URL (used for Celery broker AND pub/sub notifications)
    REDIS_URL: str = "redis://redis:6379/0"

    # WebSocket: max concurrent connections per user
    WS_MAX_CONNECTIONS_PER_USER: int = 5

    # API/runtime hardening
    # 0 disables global request timeout; use reverse-proxy timeouts in production too.
    API_REQUEST_TIMEOUT_SECONDS: float = 0
    METRICS_CELERY_QUEUES: str = "default,documents,ai,celery"
    ENABLE_TEST_UPLOAD_BYPASS: bool = False

    # Embedding: chunks per Celery task when using fan-out
    EMBEDDING_BATCH_SIZE: int = 10

    # Auth hardening
    PASSWORD_MIN_LENGTH: int = 10
    RATE_LIMIT_LOGIN_PER_MINUTE: int = 20

    # Storage backend selector: "b2" | "r2" | "s3" | "local"
    # On AWS: set STORAGE_BACKEND=s3 and fill S3_* vars below.
    STORAGE_BACKEND: str = ""

    # AWS S3 Storage (used when STORAGE_BACKEND=s3)
    S3_BUCKET_NAME: str = ""
    S3_REGION: str = "eu-central-1"
    S3_ACCESS_KEY_ID: str = ""
    S3_SECRET_ACCESS_KEY: str = ""

    # Cloudflare R2 Storage
    R2_ENABLED: bool = False  # Set to True to use R2; False to use local storage
    R2_ACCOUNT_ID: str = ""
    R2_ACCESS_KEY_ID: str = ""
    R2_SECRET_ACCESS_KEY: str = ""
    R2_BUCKET_NAME: str = ""
    R2_ENDPOINT_URL: str = ""  # e.g., https://[account-id].r2.cloudflarestorage.com
    R2_PUBLIC_URL: str = ""    # e.g., https://[bucket-name].yourdomain.com or use Render proxy URL

    # Backblaze B2 Storage
    B2_ENABLED: bool = False  # Set to True to use B2; False to use local storage
    B2_BUCKET_NAME: str = ""
    B2_APPLICATION_KEY_ID: str = ""  # Looks like: 00000xxxxxxxxxxxxxxx
    B2_APPLICATION_KEY: str = ""     # Looks like: K00xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
    B2_ENDPOINT_URL: str = ""  # e.g., https://s3.us-west-000.backblazeb2.com
    B2_PUBLIC_URL: str = ""    # e.g., https://your-custom-domain or leave empty for default B2 URLs

    # Single source of truth: repo root .env
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[3] / ".env"),
        extra="ignore",
    )

    def model_post_init(self, __context) -> None:
        # Backwards compatibility: honor APP_ENV if ENVIRONMENT wasn't explicitly set
        if "ENVIRONMENT" not in self.model_fields_set and self.APP_ENV:
            self.ENVIRONMENT = self.APP_ENV
        self.ENVIRONMENT = (self.ENVIRONMENT or "production").strip().lower()
        if not self.FRONTEND_URL:
            first_origin = next(
                (o.strip() for o in (self.FRONTEND_ORIGINS or "").split(",") if o.strip()),
                "http://localhost:5173",
            )
            self.FRONTEND_URL = first_origin
        self.FRONTEND_URL = self.FRONTEND_URL.rstrip("/")
        self.PUBLIC_API_URL = (self.PUBLIC_API_URL or "").rstrip("/")

        # Prefer explicit DATABASE_URL, otherwise fall back to Render URLs, then components.
        if self.DATABASE_URL:
            return

        candidate = self.RENDER_INTERNAL_DATABASE_URL or self.RENDER_EXTERNAL_DATABASE_URL
        if candidate:
            self.DATABASE_URL = candidate
            return

        host = self.DB_HOST or self.RENDER_DB_HOST
        user = self.DB_USER or self.RENDER_DB_USER
        password = self.DB_PASSWORD or self.RENDER_DB_PASSWORD
        name = self.DB_NAME or self.RENDER_DB_NAME
        port = self.DB_PORT or self.RENDER_DB_PORT or 5432

        if host and user and password and name:
            self.DATABASE_URL = (
                f"postgresql+asyncpg://{user}:{password}"
                f"@{host}:{port}/{name}"
            )
            return

        raise ValueError(
            "DATABASE_URL is required. Set DATABASE_URL or "
            "RENDER_INTERNAL_DATABASE_URL/RENDER_EXTERNAL_DATABASE_URL or "
            "DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME or "
            "RENDER_DB_HOST/RENDER_DB_PORT/RENDER_DB_USER/RENDER_DB_PASSWORD/RENDER_DB_NAME."
        )

    # ── Derived helpers ──────────────────────────────────────────────────
    @property
    def is_development(self) -> bool:
        return self.ENVIRONMENT in {"development", "dev", "local"}

    @property
    def is_test(self) -> bool:
        return self.ENVIRONMENT == "test"

    @property
    def is_production_like(self) -> bool:
        """Staging and production get production hardening."""
        return not (self.is_development or self.is_test)

    @property
    def docs_enabled(self) -> bool:
        if self.DOCS_ENABLED is not None:
            return bool(self.DOCS_ENABLED)
        return not self.is_production_like

    @property
    def db_ssl_required(self) -> bool:
        mode = (self.DB_SSL_MODE or "auto").lower()
        if mode == "require":
            return True
        if mode == "disable":
            return False
        return self.is_production_like

    @property
    def max_upload_bytes(self) -> int:
        return max(1, int(self.MAX_UPLOAD_MB)) * 1024 * 1024


WEAK_SECRET_VALUES = {"", "change-me", "changeme", "secret", "dev", "development", "your-secret-key"}


def production_config_errors(cfg: "Settings") -> list[str]:
    """Return a list of configuration problems that must block a production-like boot."""
    if not cfg.is_production_like:
        return []
    errors: list[str] = []
    secret = cfg.SECRET_KEY or ""
    if secret.strip().lower() in WEAK_SECRET_VALUES or len(secret) < 32:
        errors.append("SECRET_KEY must be a random value of at least 32 characters.")
    if cfg.ENABLE_DEV_LOGIN:
        errors.append("ENABLE_DEV_LOGIN must be false.")
    if cfg.ENABLE_TEST_UPLOAD_BYPASS:
        errors.append("ENABLE_TEST_UPLOAD_BYPASS must be false.")
    backend = (cfg.STORAGE_BACKEND or "").strip().lower()
    if backend in {"", "local"} and not (cfg.B2_ENABLED or cfg.R2_ENABLED):
        errors.append("STORAGE_BACKEND must be a cloud backend (s3/b2/r2), not local.")
    origins = [o.strip() for o in (cfg.FRONTEND_ORIGINS or "").split(",") if o.strip()]
    if not origins or any("localhost" in o or "127.0.0.1" in o or o == "*" for o in origins):
        errors.append("FRONTEND_ORIGINS must list only real HTTPS origins (no localhost or '*').")
    if any(o.startswith("http://") for o in origins):
        errors.append("FRONTEND_ORIGINS must use https://.")
    return errors


settings = Settings()
