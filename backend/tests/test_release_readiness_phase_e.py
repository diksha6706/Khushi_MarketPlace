"""Phase E: Production configuration, security headers, request-ID, and safe 500 tests."""

import re

from fastapi import APIRouter
from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.main import create_app


def test_production_config_rejects_placeholder_secrets_and_wildcard_cors():
    """Production Settings must fail fast on placeholder secrets, bad S3, or '*' CORS."""
    base_prod = dict(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL="postgresql+psycopg://user:pass@db:5432/khushi_prod",
        CORS_ORIGINS="https://exchange.khushi.in",
        JWT_SECRET_KEY="x9K#mP2$vL8@nQ4!wR7^tY1&zB5*cF3%hJ6",
        S3_BUCKET_NAME="khushi-prod-private-docs",
        S3_ENDPOINT_URL=None,
        S3_ACCESS_KEY=None,
        S3_SECRET_KEY=None,
    )
    # Valid IAM-role production config succeeds (and defaults payment_provider_effective to disabled)
    valid = Settings(**base_prod)
    valid.validate_production_ready()
    assert valid.cookie_secure_effective is True
    assert valid.payment_provider_effective == "disabled"

    # Production mode must refuse sandbox payment provider
    with pytest.raises(ValueError):
        Settings(**{**base_prod, "PAYMENT_PROVIDER": "sandbox"}).validate_production_ready()

    # Placeholder JWT secret rejected
    with pytest.raises(ValueError):
        Settings(
            **{
                **base_prod,
                "JWT_SECRET_KEY": "replace_with_a_strong_random_secret_at_least_32_characters",
            }
        ).validate_production_ready()

    # Wildcard or non-HTTP CORS rejected
    with pytest.raises(ValueError):
        Settings(**{**base_prod, "CORS_ORIGINS": "*"}).validate_production_ready()
    with pytest.raises(ValueError):
        Settings(**{**base_prod, "CORS_ORIGINS": "ftp://bad.example.com"}).validate_production_ready()

    # MinIO/custom endpoint without keys rejected; half-configured AWS keys rejected
    with pytest.raises(ValueError):
        Settings(
            **{**base_prod, "S3_ENDPOINT_URL": "https://s3.internal:9000"}
        ).validate_production_ready()
    with pytest.raises(ValueError):
        Settings(**{**base_prod, "S3_ACCESS_KEY": "AKIA_ONLY_ONE_KEY"}).validate_production_ready()
    with pytest.raises(ValueError):
        Settings(
            **{
                **base_prod,
                "S3_ENDPOINT_URL": "https://s3.internal:9000",
                "S3_ACCESS_KEY": "change_me_minio_admin",
                "S3_SECRET_KEY": "real_secret_key_value_123",
            }
        ).validate_production_ready()


def test_security_headers_and_request_id_present(client):
    """Safe X-Request-ID is echoed, unsafe IDs are replaced, and security headers are set."""
    safe_res = client.get(
        "/api/v1/health", headers={"X-Request-ID": "req-e2e_123.abc"}
    )
    assert safe_res.status_code == 200
    assert safe_res.headers["X-Request-ID"] == "req-e2e_123.abc"
    assert safe_res.headers["X-Content-Type-Options"] == "nosniff"
    assert safe_res.headers["X-Frame-Options"] == "DENY"
    assert safe_res.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"

    unsafe_res = client.get(
        "/api/v1/health", headers={"X-Request-ID": "<script>alert(1)</script>"}
    )
    assert unsafe_res.status_code == 200
    generated_id = unsafe_res.headers["X-Request-ID"]
    assert re.match(r"^[0-9a-f-]{36}$", generated_id)


def test_production_mode_disables_openapi_docs(monkeypatch):
    """Swagger, ReDoc, and OpenAPI schema must return 404 in APP_ENV=production."""
    prod_settings = Settings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL="postgresql+psycopg://user:pass@127.0.0.1:5432/khushi_marketplace_test",
        CORS_ORIGINS="https://exchange.khushi.in",
        JWT_SECRET_KEY="x9K#mP2$vL8@nQ4!wR7^tY1&zB5*cF3%hJ6",
        S3_BUCKET_NAME="khushi-prod-private-docs",
    )
    monkeypatch.setattr("app.main.get_settings", lambda: prod_settings)
    prod_app = create_app()
    with TestClient(prod_app) as prod_client:
        assert prod_client.get("/docs").status_code == 404
        assert prod_client.get("/redoc").status_code == 404
        assert prod_client.get("/api/v1/openapi.json").status_code == 404


def test_unhandled_exception_returns_safe_json_500():
    """Unhandled exceptions must return JSON 500 with request_id and no traceback leak."""
    test_app = create_app()
    boom_router = APIRouter()

    @boom_router.get("/api/v1/_test_boom")
    def _boom():
        raise RuntimeError("sensitive_internal_db_string_should_never_leak")

    test_app.include_router(boom_router)

    with TestClient(test_app, raise_server_exceptions=False) as err_client:
        res = err_client.get(
            "/api/v1/_test_boom",
            headers={"X-Request-ID": "boom-req-42"},
        )
    assert res.status_code == 500
    assert res.headers["X-Request-ID"] == "boom-req-42"
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    body = res.json()
    assert body["detail"] == "An internal server error occurred."
    assert body["request_id"] == "boom-req-42"
    assert "sensitive_internal_db_string_should_never_leak" not in res.text
    assert "Traceback" not in res.text
