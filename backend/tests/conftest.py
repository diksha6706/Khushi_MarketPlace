"""Pytest fixtures backed strictly by the isolated khushi_marketplace_test database."""

import os
from pathlib import Path
import sys

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

EXPECTED_TEST_DB_NAME = "khushi_marketplace_test"

# Point tests strictly at the isolated PostgreSQL test database before importing app settings.
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    f"postgresql+psycopg://diksha6706@127.0.0.1:5432/{EXPECTED_TEST_DB_NAME}",
)


def _assert_safe_test_database_url(raw_url: str) -> None:
    """Fail closed if the configured database is not strictly khushi_marketplace_test."""
    if os.environ.get("APP_ENV", "").strip().lower() == "production":
        raise RuntimeError(
            "SAFETY ABORT: Refusing to run automated tests with APP_ENV=production."
        )
    parsed = make_url(raw_url)
    if parsed.database != EXPECTED_TEST_DB_NAME:
        raise RuntimeError(
            f"SAFETY ABORT: Expected test database '{EXPECTED_TEST_DB_NAME}', "
            f"got '{parsed.database}'. Never run tests against dev or production DBs."
        )


_assert_safe_test_database_url(TEST_DATABASE_URL)

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ.setdefault(
    "JWT_SECRET_KEY", "test_only_secret_key_that_is_over_32_characters_long"
)
os.environ["APP_ENV"] = "test"

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.core.database import get_db  # noqa: E402
from app.core.rate_limit import rate_limiter  # noqa: E402
from app.core.storage import S3StorageService, get_storage_service  # noqa: E402
from app.main import app  # noqa: E402

get_settings.cache_clear()
_assert_safe_test_database_url(get_settings().DATABASE_URL)

test_engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
TestSessionLocal = sessionmaker(
    bind=test_engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    class_=Session,
)


def _verify_live_db_name() -> None:
    """Confirm active PostgreSQL connection is strictly khushi_marketplace_test."""
    with test_engine.connect() as conn:
        current_db = conn.execute(text("SELECT current_database()")).scalar()
    if current_db != EXPECTED_TEST_DB_NAME:
        raise RuntimeError(
            f"SAFETY ABORT: Connected PostgreSQL database is '{current_db}', "
            f"expected '{EXPECTED_TEST_DB_NAME}'."
        )


class InMemoryS3Double(S3StorageService):
    """Isolated S3/MinIO test double storing objects in memory during tests."""

    def __init__(self, settings):
        super().__init__(settings=settings, client=object())
        self.objects: dict[str, tuple[bytes, str]] = {}

    def ensure_private_bucket(self) -> None:
        return None

    def put_private_object(
        self, *, storage_key: str, content: bytes, content_type: str
    ) -> None:
        self.objects[storage_key] = (content, content_type)

    def generate_presigned_download_url(
        self,
        *,
        storage_key: str,
        filename: str,
        content_type: str,
        expires_in: int | None = None,
    ) -> str:
        ttl = expires_in or self.settings.PRESIGNED_URL_EXPIRE_SECONDS
        return (
            f"http://localhost:9000/{self.bucket_name}/{storage_key}"
            f"?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires={ttl}"
        )

    def delete_object(self, *, storage_key: str) -> None:
        self.objects.pop(storage_key, None)


@pytest.fixture(scope="session", autouse=True)
def apply_migrations():
    """Verify isolated test DB and run Alembic migrations once per test session."""
    _assert_safe_test_database_url(TEST_DATABASE_URL)
    _verify_live_db_name()
    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.upgrade(alembic_cfg, "head")
    yield
    test_engine.dispose()


@pytest.fixture(autouse=True)
def clean_tables():
    """Verify isolated test DB, reset in-memory rate limits, and truncate all tables."""
    _verify_live_db_name()
    rate_limiter.clear()
    with test_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE "
                "email_deliveries, "
                "notifications, "
                "settlement_line_items, "
                "settlement_batches, "
                "ledger_entries, "
                "ledger_transactions, "
                "ledger_accounts, "
                "commission_configs, "
                "payment_refunds, "
                "payment_webhook_events, "
                "payment_attempts, "
                "inventory_reservations, "
                "order_items, "
                "supplier_orders, "
                "orders, "
                "diamond_quotations, "
                "diamond_enquiries, "
                "diamond_media, "
                "diamond_certifications, "
                "diamonds, "
                "supplier_documents, "
                "supplier_profiles, "
                "audit_logs, "
                "documents, "
                "refresh_tokens, "
                "business_memberships, "
                "business_accounts, "
                "users "
                "RESTART IDENTITY CASCADE"
            )
        )
    yield


@pytest.fixture()
def db_session():
    """Provide a direct SQLAlchemy session for assertions and setup."""
    session = TestSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def storage_double():
    """Provide an isolated S3 storage test double."""
    return InMemoryS3Double(settings=get_settings())


@pytest.fixture()
def client():
    """Provide a FastAPI TestClient wired to the real PostgreSQL test database."""

    def _override_get_db():
        db = TestSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture()
def isolated_client(storage_double):
    """TestClient wired to khushi_marketplace_test and isolated S3 double."""

    def _override_get_db():
        db = TestSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_storage_service] = lambda: storage_double
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
