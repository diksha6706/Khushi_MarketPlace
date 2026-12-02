"""Isolated FastAPI test server for Playwright E2E testing on 127.0.0.1:8001.

Fail-closed safety:
- Enforces DATABASE_URL database == 'khushi_marketplace_test'.
- Refuses to boot if APP_ENV == 'production'.
- Overrides S3StorageService with an isolated in-memory storage double.
"""

import os
from pathlib import Path
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import text
import uvicorn

EXPECTED_TEST_DB_NAME = "khushi_marketplace_test"
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    f"postgresql+psycopg://diksha6706@127.0.0.1:5432/{EXPECTED_TEST_DB_NAME}",
)

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["APP_ENV"] = "test"
os.environ.setdefault(
    "JWT_SECRET_KEY", "e2e_test_only_secret_key_that_is_over_32_characters_long"
)
os.environ.setdefault(
    "CORS_ORIGINS", "http://127.0.0.1:3001,http://localhost:3001"
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from tests.conftest import (  # noqa: E402
    InMemoryS3Double,
    _assert_safe_test_database_url,
    _verify_live_db_name,
)
from app.core.config import get_settings  # noqa: E402
from app.core.storage import get_storage_service  # noqa: E402
from app.main import app  # noqa: E402


def main() -> None:
    _assert_safe_test_database_url(TEST_DATABASE_URL)
    get_settings.cache_clear()
    _assert_safe_test_database_url(get_settings().DATABASE_URL)
    _verify_live_db_name()

    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    command.upgrade(alembic_cfg, "head")

    storage_double = InMemoryS3Double(settings=get_settings())
    app.dependency_overrides[get_storage_service] = lambda: storage_double

    uvicorn.run(app, host="127.0.0.1", port=8001, log_level="warning")


if __name__ == "__main__":
    main()
