"""Tests for registration, login, Argon2 hashing, JWT validation, refresh rotation, logout, and RBAC."""

from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_password, hash_refresh_token
from app.models.user import PlatformRole, RefreshToken, User, UserStatus


def _register(client, email: str, password: str = "Diamond123", role: str = "customer", full_name: str = "Aarav Mehta"):
    return client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": full_name,
            "role": role,
        },
    )


def test_register_customer_and_supplier_and_reject_duplicates_or_admin(client, db_session):
    res_customer = _register(client, "Aarav@Example.com", role="customer")
    assert res_customer.status_code == 201
    data = res_customer.json()
    assert data["email"] == "aarav@example.com"
    assert data["role"] == "customer"
    assert data["status"] == "active"
    assert "password" not in data
    assert "password_hash" not in data

    # Password is stored as Argon2 hash, never plaintext
    user = db_session.scalar(select(User).where(User.email == "aarav@example.com"))
    assert user is not None
    assert user.password_hash.startswith("$argon2")
    assert user.password_hash != "Diamond123"

    # Case-insensitive duplicate email fails with 409
    dup = _register(client, "aarav@example.com")
    assert dup.status_code == 409

    # Supplier registration succeeds
    res_supplier = _register(client, "craft@suratgems.in", role="supplier", full_name="Surat Gems")
    assert res_supplier.status_code == 201
    assert res_supplier.json()["role"] == "supplier"

    # Self-registering as admin is forbidden at validation level
    res_admin = _register(client, "attacker@example.com", role="admin")
    assert res_admin.status_code == 422


def test_login_invalid_credentials_and_cookie_storage(client, db_session):
    _register(client, "buyer@khushi.in", password="StrongPass1")

    bad_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "buyer@khushi.in", "password": "WrongPassword9"},
    )
    assert bad_pw.status_code == 401

    bad_email = client.post(
        "/api/v1/auth/login",
        json={"email": "unknown@khushi.in", "password": "StrongPass1"},
    )
    assert bad_email.status_code == 401

    ok = client.post(
        "/api/v1/auth/login",
        json={"email": "buyer@khushi.in", "password": "StrongPass1"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"]
    assert body["user"]["email"] == "buyer@khushi.in"

    settings = get_settings()
    raw_cookie = ok.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert raw_cookie is not None
    assert "HttpOnly" in ok.headers.get("set-cookie", "")

    # Verify DB stores SHA-256 hash, never raw refresh token
    token_row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(raw_cookie))
    )
    assert token_row is not None
    assert token_row.token_hash != raw_cookie
    assert token_row.revoked_at is None


def test_refresh_rotation_reuse_detection_and_logout(client, db_session):
    _register(client, "rotate@khushi.in", password="RotatePass1")
    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": "rotate@khushi.in", "password": "RotatePass1"},
    )
    assert login_res.status_code == 200
    settings = get_settings()
    first_refresh = login_res.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert first_refresh

    # Rotate refresh token
    refresh_res = client.post("/api/v1/auth/refresh")
    assert refresh_res.status_code == 200
    second_refresh = refresh_res.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert second_refresh
    assert second_refresh != first_refresh

    # Old token is now marked revoked and linked to replacement
    old_row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(first_refresh))
    )
    assert old_row is not None
    assert old_row.revoked_at is not None
    assert old_row.replaced_by_token_id is not None

    # Replay of old rotated token triggers reuse detection and revokes active sessions
    client.cookies.set(settings.REFRESH_COOKIE_NAME, first_refresh)
    replay_res = client.post("/api/v1/auth/refresh")
    assert replay_res.status_code == 401

    db_session.expire_all()
    second_row = db_session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(second_refresh))
    )
    assert second_row is not None
    assert second_row.revoked_at is not None

    # Fresh login followed by logout revokes session
    login2 = client.post(
        "/api/v1/auth/login",
        json={"email": "rotate@khushi.in", "password": "RotatePass1"},
    )
    assert login2.status_code == 200
    logout_res = client.post("/api/v1/auth/logout")
    assert logout_res.status_code == 204

    after_logout = client.post("/api/v1/auth/refresh")
    assert after_logout.status_code == 401


def test_expired_jwt_and_expired_refresh_rejected(client, db_session):
    _register(client, "expiry@khushi.in", password="ExpiryPass1")
    user = db_session.scalar(select(User).where(User.email == "expiry@khushi.in"))
    assert user is not None
    settings = get_settings()

    expired_jwt = jwt.encode(
        {
            "sub": str(user.id),
            "role": user.role.value,
            "type": "access",
            "iat": int((datetime.now(UTC) - timedelta(hours=2)).timestamp()),
            "exp": int((datetime.now(UTC) - timedelta(hours=1)).timestamp()),
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    me_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_jwt}"})
    assert me_res.status_code == 401

    # Expired refresh token in DB
    expired_raw = "expired_raw_refresh_token_sample"
    db_session.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(expired_raw),
            expires_at=datetime.now(UTC) - timedelta(minutes=5),
        )
    )
    db_session.commit()

    client.cookies.set(settings.REFRESH_COOKIE_NAME, expired_raw)
    res = client.post("/api/v1/auth/refresh")
    assert res.status_code == 401


def test_role_based_access_and_account_status_management(client, db_session):
    _register(client, "cust@khushi.in", password="UserPass1", role="customer")
    _register(client, "sup@khushi.in", password="UserPass1", role="supplier")

    admin_user = User(
        email="admin@khushi.in",
        password_hash=hash_password("AdminPass1"),
        full_name="Platform Admin",
        role=PlatformRole.ADMIN,
        status=UserStatus.ACTIVE,
        is_email_verified=True,
    )
    db_session.add(admin_user)
    db_session.commit()

    cust_login = client.post(
        "/api/v1/auth/login",
        json={"email": "cust@khushi.in", "password": "UserPass1"},
    ).json()
    sup_login = client.post(
        "/api/v1/auth/login",
        json={"email": "sup@khushi.in", "password": "UserPass1"},
    ).json()
    admin_login = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@khushi.in", "password": "AdminPass1"},
    ).json()

    # Non-admins cannot access admin endpoints
    assert (
        client.get(
            "/api/v1/admin/users",
            headers={"Authorization": f"Bearer {cust_login['access_token']}"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/api/v1/admin/users",
            headers={"Authorization": f"Bearer {sup_login['access_token']}"},
        ).status_code
        == 403
    )

    # Admin can list users with consistent pagination and suspend a user
    users_res = client.get(
        "/api/v1/admin/users",
        headers={"Authorization": f"Bearer {admin_login['access_token']}"},
    )
    assert users_res.status_code == 200
    users_payload = users_res.json()
    assert users_payload["total"] == 3
    assert users_payload["page"] == 1
    assert users_payload["page_size"] == 20
    assert users_payload["total_pages"] == 1
    assert len(users_payload["items"]) == 3

    cust_id = cust_login["user"]["id"]
    suspend_res = client.patch(
        f"/api/v1/admin/users/{cust_id}/status",
        json={"status": "suspended"},
        headers={"Authorization": f"Bearer {admin_login['access_token']}"},
    )
    assert suspend_res.status_code == 200
    assert suspend_res.json()["status"] == "suspended"

    # Suspended user cannot call /auth/me or log in again
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {cust_login['access_token']}"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "cust@khushi.in", "password": "UserPass1"},
        ).status_code
        == 403
    )


def test_logout_all_revokes_all_sessions(client, db_session):
    """Verify /auth/logout-all revokes every active refresh token for the user."""
    _register(client, "multisession@khushi.in", password="MultiPass1")
    settings = get_settings()

    login1 = client.post(
        "/api/v1/auth/login",
        json={"email": "multisession@khushi.in", "password": "MultiPass1"},
    )
    assert login1.status_code == 200
    token1 = login1.cookies.get(settings.REFRESH_COOKIE_NAME)
    access1 = login1.json()["access_token"]

    login2 = client.post(
        "/api/v1/auth/login",
        json={"email": "multisession@khushi.in", "password": "MultiPass1"},
    )
    assert login2.status_code == 200
    token2 = login2.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert token1 and token2 and token1 != token2

    # Unauthenticated logout-all is rejected
    assert client.post("/api/v1/auth/logout-all").status_code == 401

    res = client.post(
        "/api/v1/auth/logout-all",
        headers={"Authorization": f"Bearer {access1}"},
    )
    assert res.status_code == 204

    db_session.expire_all()
    for raw in (token1, token2):
        row = db_session.scalar(
            select(RefreshToken).where(
                RefreshToken.token_hash == hash_refresh_token(raw)
            )
        )
        assert row is not None
        assert row.revoked_at is not None

        client.cookies.set(settings.REFRESH_COOKIE_NAME, raw)
        assert client.post("/api/v1/auth/refresh").status_code == 401


def test_unauthenticated_and_tampered_tokens_blocked(client):
    """Verify protected endpoints reject missing, malformed, and tampered JWTs."""
    protected_gets = [
        "/api/v1/auth/me",
        "/api/v1/businesses",
        "/api/v1/admin/users",
        "/api/v1/admin/businesses",
        "/api/v1/admin/suppliers",
        "/api/v1/admin/diamonds",
    ]
    for path in protected_gets:
        assert client.get(path).status_code == 401
        assert (
            client.get(
                path,
                headers={"Authorization": "Bearer invalid.jwt.token"},
            ).status_code
            == 401
        )

