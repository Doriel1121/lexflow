import os

# Deterministic, isolated test environment: env vars take precedence over the
# developer's .env, so tests never hit real AI providers, buckets or Redis.
os.environ["ENVIRONMENT"] = "test"
os.environ["B2_ENABLED"] = "false"
os.environ["R2_ENABLED"] = "false"
os.environ["STORAGE_BACKEND"] = "local"
os.environ.setdefault("SECRET_KEY", "test-secret-key-that-is-long-enough-123456")
for _key in (
    "AI_PROVIDER", "AI_READER_PROVIDER", "AI_DRAFTING_PROVIDER", "AI_EMBEDDING_PROVIDER",
    "AI_FALLBACK_PROVIDER", "AI_LEGAL_REASONING_PROVIDER", "AI_LEGAL_DRAFTING_PROVIDER",
    "AI_LONG_CONTEXT_PROVIDER", "AI_DOCUMENT_ANALYSIS_PROVIDER", "AI_CLASSIFICATION_PROVIDER",
    "AI_LOW_RISK_PROVIDER",
):
    os.environ[_key] = ""
os.environ["AI_PROVIDER"] = "gemini"
for _key in ("GEMINI_API_KEY", "COHERE_API_KEY", "OPENROUTER_API_KEY", "OLLAMA_MODEL", "SMTP_HOST", "CLAMAV_HOST"):
    os.environ[_key] = ""
if os.getenv("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]

import sys
import asyncio
from typing import AsyncGenerator, Generator
import pytest
import pytest_asyncio

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from app.main import app
from app.db.base import Base
from app.db.session import get_db
from app.core.config import settings

# Override the database URL for testing
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL") or settings.DATABASE_URL.replace("renew_legalos_db", "renew_legalos_test_db").replace("lexflow_db", "lexflow_test_db")
if "@db:" in TEST_DATABASE_URL:
    TEST_DATABASE_URL = TEST_DATABASE_URL.replace("@db:", "@127.0.0.1:")

# Setup async engine for session-level database creation/teardown
session_engine = create_async_engine(TEST_DATABASE_URL, echo=False)

@pytest_asyncio.fixture(scope="session", loop_scope="session", autouse=True)
async def setup_test_db():
    """
    Fixture to set up and tear down the test database.
    Creates tables before tests, drops them after tests.
    """
    try:
        async with session_engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
            await conn.run_sync(Base.metadata.create_all)
        yield
        async with session_engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA public CASCADE;"))
            await conn.execute(text("CREATE SCHEMA public;"))
    except Exception as e:
        print(f"Skipping DB setup due to error: {e}")
        yield
    finally:
        await session_engine.dispose()

@pytest_asyncio.fixture(scope="function")
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Fixture that provides a clean, independent database session for each test function.
    Creates a new engine for the current test's event loop and disposes it afterwards.
    """
    engine = create_async_engine(TEST_DATABASE_URL, echo=False)
    async_session = async_sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        # Mock commit as flush to prevent object expiration and actual database commits
        session.commit = session.flush
        yield session
        await session.rollback() # Rollback changes after each test
    await engine.dispose()

@pytest_asyncio.fixture(scope="function")
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """
    Fixture for a FastAPI test client, overriding the get_db dependency.
    """
    from httpx import ASGITransport

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()



# ── Shared factories ────────────────────────────────────────────────────────
import uuid as _uuid

from app.core.redis_client import memory_kv as _memory_kv
from app.core.security import create_access_token, get_password_hash, user_claims
from app.db.models.organization import Organization
from app.db.models.user import User, UserRole

DEFAULT_TEST_PASSWORD = "Str0ng-Test-Passw0rd"


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """Rate limits / lockouts / refresh families live in the in-memory store in tests."""
    _memory_kv.clear()
    yield
    _memory_kv.clear()


@pytest_asyncio.fixture
async def make_org(db_session):
    async def _make(name: str = "Test Firm") -> Organization:
        org = Organization(name=name, slug=f"firm-{_uuid.uuid4().hex[:10]}", is_active=True)
        db_session.add(org)
        await db_session.flush()
        return org

    return _make


@pytest_asyncio.fixture
async def make_user(db_session):
    async def _make(
        org: Organization | None = None,
        role: UserRole = UserRole.LAWYER,
        email: str | None = None,
        password: str = DEFAULT_TEST_PASSWORD,
        is_superuser: bool = False,
        is_active: bool = True,
    ) -> User:
        user = User(
            email=email or f"user-{_uuid.uuid4().hex[:10]}@example.com",
            hashed_password=get_password_hash(password),
            full_name="Test User",
            is_active=is_active,
            is_superuser=is_superuser,
            role=role,
            organization_id=org.id if org else None,
        )
        db_session.add(user)
        await db_session.flush()
        return user

    return _make


def auth_headers(user: User) -> dict:
    return {"Authorization": f"Bearer {create_access_token(user_claims(user))}"}
