"""Integration and failure-path tests for /api/v1/health."""

from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import get_db
from app.main import app


def test_health_check_live_postgresql() -> None:
    """Verify /api/v1/health succeeds against the real PostgreSQL database."""
    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "healthy"
    assert payload["database"] == "connected"
    assert payload["default_currency"] == "INR"


def test_health_check_returns_503_when_database_unavailable() -> None:
    """Verify /api/v1/health reports 503 if PostgreSQL query fails."""

    class FailingSession:
        def execute(self, *_args, **_kwargs):
            raise SQLAlchemyError("Simulated connection failure")

    def override_get_db():
        yield FailingSession()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "unhealthy"
    assert payload["database"] == "disconnected"
