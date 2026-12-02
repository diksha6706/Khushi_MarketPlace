"""Phase D: Security, JWT/refresh-token, RBAC, isolation, and payload safety tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import uuid

import jwt
from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_password, password_needs_rehash, verify_password
from app.models.business import BusinessAccount
from app.models.supplier import SupplierProfile
from app.models.user import PlatformRole, RefreshToken, User, UserStatus


def _register_and_login(
    client,
    *,
    email: str,
    password: str = "StrongPass1",
    full_name: str = "Test User",
    role: str = "customer",
) -> tuple[str, dict]:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": full_name,
            "role": role,
        },
    )
    assert reg.status_code == 201, reg.text
    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    body = login.json()
    return body["access_token"], body["user"]


def _create_admin_token(client, db_session, *, email: str = "sec_admin@khushi.in") -> str:
    admin = User(
        email=email,
        password_hash=hash_password("AdminPass123"),
        full_name="Security Admin",
        role=PlatformRole.ADMIN,
        status=UserStatus.ACTIVE,
        is_email_verified=True,
    )
    db_session.add(admin)
    db_session.commit()
    res = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "AdminPass123"},
    )
    assert res.status_code == 200, res.text
    return res.json()["access_token"]


def _setup_approved_supplier(
    client,
    db_session,
    *,
    email: str,
    legal_name: str,
    display_name: str,
    admin_token: str,
) -> tuple[str, str, str]:
    sup_token, _ = _register_and_login(
        client, email=email, full_name=display_name, role="supplier"
    )
    biz_res = client.post(
        "/api/v1/businesses",
        json={"account_type": "supplier", "legal_name": legal_name},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert biz_res.status_code == 201, biz_res.text
    biz_id = biz_res.json()["id"]

    prof_res = client.put(
        f"/api/v1/suppliers/businesses/{biz_id}/profile",
        json={
            "display_name": display_name,
            "registration_number": f"REG-{biz_id[:8]}",
            "tax_id": f"27AABCS{biz_id[:4].upper()}1Z5",
            "contact_email": email,
            "contact_phone": "+919820012345",
            "address_line1": "Bharat Diamond Bourse, BKC",
            "city": "Mumbai",
            "postal_code": "400051",
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert prof_res.status_code == 200, prof_res.text
    profile_id = prof_res.json()["id"]

    kyc_res = client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/documents",
        data={"document_type": "trade_license"},
        files={"file": ("kyc.pdf", b"%PDF-1.4\n%kyc", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert kyc_res.status_code == 201, kyc_res.text

    sub_res = client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/submit",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert sub_res.status_code == 200, sub_res.text

    app_res = client.post(
        f"/api/v1/admin/suppliers/{profile_id}/review",
        json={"decision": "approved"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert app_res.status_code == 200, app_res.text
    return sup_token, biz_id, profile_id


def _sample_diamond_payload(sku: str = "SEC-001") -> dict:
    return {
        "sku": sku,
        "title": "1.50ct D VVS1 Round Brilliant",
        "origin_type": "natural",
        "shape": "round",
        "carat": "1.500",
        "color": "D",
        "clarity": "VVS1",
        "cut": "ideal",
        "polish": "excellent",
        "symmetry": "excellent",
        "fluorescence": "none",
        "currency": "INR",
        "price_per_carat": "400000.0000",
        "quantity_available": 1,
    }


def test_jwt_claim_type_algorithm_and_sub_tampering_rejected(client, db_session):
    """Reject wrong token type, alg=none/HS512, missing claims, and unknown user sub."""
    _, user = _register_and_login(client, email="jwt_test@khushi.in")
    settings = get_settings()
    now = datetime.now(UTC)

    wrong_type = jwt.encode(
        {
            "sub": user["id"],
            "role": "customer",
            "type": "refresh",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    unknown_sub = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "role": "admin",
            "type": "access",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    wrong_alg = jwt.encode(
        {
            "sub": user["id"],
            "role": "customer",
            "type": "access",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        settings.JWT_SECRET_KEY,
        algorithm="HS512",
    )
    alg_none = jwt.encode(
        {
            "sub": user["id"],
            "role": "admin",
            "type": "access",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        "",
        algorithm="none",
    )
    missing_role = jwt.encode(
        {
            "sub": user["id"],
            "type": "access",
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=10)).timestamp()),
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )

    for bad_token in (wrong_type, unknown_sub, wrong_alg, alg_none, missing_role):
        res = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {bad_token}"},
        )
        assert res.status_code == 401


def test_argon2_password_hashing_and_malformed_hash_handling(client, db_session):
    """Verify Argon2id storage, malformed hash safety, and suspended/inactive login block."""
    _, user_dict = _register_and_login(
        client, email="argon_user@khushi.in", password="ArgonPassword1"
    )
    user = db_session.get(User, uuid.UUID(user_dict["id"]))
    assert user is not None
    assert user.password_hash.startswith("$argon2id$")
    assert "ArgonPassword1" not in user.password_hash
    assert verify_password("ArgonPassword1", user.password_hash) is True
    assert verify_password("WrongPassword1", user.password_hash) is False
    assert verify_password("ArgonPassword1", "not-a-valid-argon-hash") is False
    assert password_needs_rehash(user.password_hash) is False

    # Suspended user cannot log in even with valid password
    user.status = UserStatus.SUSPENDED
    db_session.commit()
    res = client.post(
        "/api/v1/auth/login",
        json={"email": "argon_user@khushi.in", "password": "ArgonPassword1"},
    )
    assert res.status_code == 403


def test_concurrent_refresh_token_reuse_and_revocation_safety(client, db_session):
    """Concurrent refresh with the same token must allow at most one winner."""
    _register_and_login(client, email="race_user@khushi.in")
    raw_refresh = client.cookies.get("khushi_refresh_token")
    assert raw_refresh is not None

    def _do_refresh():
        # Separate cookie per call to simulate concurrent clients replaying the same token
        return client.post(
            "/api/v1/auth/refresh",
            cookies={"khushi_refresh_token": raw_refresh},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_do_refresh)
        f2 = pool.submit(_do_refresh)
        r1, r2 = f1.result(), f2.result()

    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [200, 401], f"Unexpected concurrent refresh statuses: {statuses}"

    # Verify only 1 active (unrevoked) descendant token remains or family was revoked
    active_tokens = db_session.scalars(
        select(RefreshToken).where(RefreshToken.revoked_at.is_(None))
    ).all()
    assert len(active_tokens) <= 1


def test_cross_supplier_and_cross_business_isolation(isolated_client, db_session):
    """Suppliers and business owners cannot mutate or read another tenant's assets."""
    admin_token = _create_admin_token(isolated_client, db_session)
    sup_a_token, biz_a_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="iso_a@khushi.in",
        legal_name="Iso Alpha Ltd",
        display_name="Iso Alpha",
        admin_token=admin_token,
    )
    sup_b_token, biz_b_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="iso_b@khushi.in",
        legal_name="Iso Beta Ltd",
        display_name="Iso Beta",
        admin_token=admin_token,
    )

    # Supplier A creates a diamond + certification + media
    d_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_a_id}/diamonds",
        json=_sample_diamond_payload("ISO-001"),
        headers={"Authorization": f"Bearer {sup_a_token}"},
    )
    assert d_res.status_code == 201
    diamond_id = d_res.json()["id"]

    # Supplier B cannot list, patch, submit, or toggle availability on Supplier A's business/diamond
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz_a_id}/diamonds",
            headers={"Authorization": f"Bearer {sup_b_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.patch(
            f"/api/v1/suppliers/businesses/{biz_a_id}/diamonds/{diamond_id}",
            json={"title": "Hijacked Title"},
            headers={"Authorization": f"Bearer {sup_b_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_a_id}/diamonds/{diamond_id}/submit",
            headers={"Authorization": f"Bearer {sup_b_token}"},
        ).status_code
        == 403
    )
    # Supplier B passing their own business_id with Supplier A's diamond_id gets 404
    assert (
        isolated_client.patch(
            f"/api/v1/suppliers/businesses/{biz_b_id}/diamonds/{diamond_id}",
            json={"title": "Cross Tenant Probe"},
            headers={"Authorization": f"Bearer {sup_b_token}"},
        ).status_code
        == 404
    )

    # Supplier B cannot read or mutate Supplier A's business documents or memberships
    assert (
        isolated_client.get(
            f"/api/v1/businesses/{biz_a_id}/documents",
            headers={"Authorization": f"Bearer {sup_b_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.post(
            f"/api/v1/businesses/{biz_a_id}/members",
            json={"email": "iso_b@khushi.in", "member_role": "owner"},
            headers={"Authorization": f"Bearer {sup_b_token}"},
        ).status_code
        == 403
    )


def test_business_member_role_matrix_owner_manager_buyer(isolated_client, db_session):
    """Verify Owner, Manager, and Buyer boundaries on onboarding, docs, and inventory."""
    admin_token = _create_admin_token(isolated_client, db_session)
    owner_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="matrix_owner@khushi.in",
        legal_name="Matrix Gems Pvt Ltd",
        display_name="Matrix Gems",
        admin_token=admin_token,
    )
    manager_token, _ = _register_and_login(
        isolated_client, email="matrix_mgr@khushi.in", role="supplier"
    )
    buyer_token, _ = _register_and_login(
        isolated_client, email="matrix_buyer@khushi.in", role="supplier"
    )

    assert (
        isolated_client.post(
            f"/api/v1/businesses/{biz_id}/members",
            json={"email": "matrix_mgr@khushi.in", "member_role": "manager"},
            headers={"Authorization": f"Bearer {owner_token}"},
        ).status_code
        == 201
    )
    assert (
        isolated_client.post(
            f"/api/v1/businesses/{biz_id}/members",
            json={"email": "matrix_buyer@khushi.in", "member_role": "buyer"},
            headers={"Authorization": f"Bearer {owner_token}"},
        ).status_code
        == 201
    )

    # Upload a corporate document as manager (allowed)
    corp_doc = isolated_client.post(
        f"/api/v1/businesses/{biz_id}/documents",
        data={"document_type": "business_registration"},
        files={"file": ("corp.pdf", b"%PDF-1.4\n%corp", "application/pdf")},
        headers={"Authorization": f"Bearer {manager_token}"},
    )
    assert corp_doc.status_code == 201
    corp_doc_id = corp_doc.json()["id"]

    # Buyer cannot list corporate documents, download corporate docs, or download supplier KYC docs
    assert (
        isolated_client.get(
            f"/api/v1/businesses/{biz_id}/documents",
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.get(
            f"/api/v1/documents/{corp_doc_id}/download-url",
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )
    sup_detail = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz_id}/profile",
        headers={"Authorization": f"Bearer {owner_token}"},
    ).json()
    kyc_doc_id = sup_detail["documents"][0]["id"]
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/documents/{kyc_doc_id}/download-url",
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )

    # Manager CAN download corporate & KYC docs and create diamonds, but CANNOT submit onboarding
    assert (
        isolated_client.get(
            f"/api/v1/documents/{corp_doc_id}/download-url",
            headers={"Authorization": f"Bearer {manager_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/documents/{kyc_doc_id}/download-url",
            headers={"Authorization": f"Bearer {manager_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.post(
            f"/api/v1/businesses/{biz_id}/onboarding/submit",
            headers={"Authorization": f"Bearer {manager_token}"},
        ).status_code
        == 403
    )

    # Buyer CAN read supplier inventory list (read-only), CANNOT create diamonds
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
            json=_sample_diamond_payload("MTRX-1"),
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )


def test_unverified_suspended_and_inactive_supplier_asset_blocking(
    isolated_client, db_session
):
    """Approved supplier lock, inactive business, unavailable stone, and suspended KYC blocking."""
    admin_token = _create_admin_token(isolated_client, db_session)
    sup_token, biz_id, profile_id = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="asset_sup@khushi.in",
        legal_name="Asset Lock Jewels",
        display_name="Asset Lock",
        admin_token=admin_token,
    )

    # Approved supplier profile cannot be mutated
    lock_res = isolated_client.put(
        f"/api/v1/suppliers/businesses/{biz_id}/profile",
        json={"display_name": "Mutated After Approval"},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert lock_res.status_code == 409

    # Create, attach cert+media, submit, and publish a diamond
    d_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json=_sample_diamond_payload("ASSET-1"),
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert d_res.status_code == 201
    diamond_id = d_res.json()["id"]

    cert = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
        json={"lab_name": "GIA", "certificate_number": "GIA-LOCK-999"},
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()
    cert_file = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications/{cert['id']}/file",
        files={"file": ("cert.pdf", b"%PDF-1.4\n%cert", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert cert_file.status_code == 200
    media_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
        data={"media_type": "image", "is_primary": "true", "sort_order": "0"},
        files={"file": ("photo.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32, "image/png")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert media_res.status_code == 201
    media_id = media_res.json()["id"]

    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{diamond_id}/moderate",
            json={"decision": "published"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )

    # While available & active, signed media & cert URLs work
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{diamond_id}/media/{media_id}/url"
        ).status_code
        == 200
    )
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{diamond_id}/certifications/{cert['id']}/url"
        ).status_code
        == 200
    )

    # Mark unavailable -> signed asset URLs must return 404
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/availability",
            json={"is_available": False},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{diamond_id}/media/{media_id}/url"
        ).status_code
        == 404
    )
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{diamond_id}/certifications/{cert['id']}/url"
        ).status_code
        == 404
    )

    # Restore availability, then deactivate BusinessAccount -> hidden from public & signed URLs
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/availability",
            json={"is_available": True},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    biz_obj = db_session.get(BusinessAccount, uuid.UUID(biz_id))
    biz_obj.is_active = False
    db_session.commit()

    assert isolated_client.get(f"/api/v1/diamonds/{diamond_id}").status_code == 404
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{diamond_id}/media/{media_id}/url"
        ).status_code
        == 404
    )
    pub_list = isolated_client.get("/api/v1/diamonds").json()
    assert pub_list["total"] == 0

    # Reactivate business, then suspend supplier -> supplier member cannot download KYC doc
    biz_obj.is_active = True
    db_session.commit()
    assert (
        isolated_client.post(
            f"/api/v1/admin/suppliers/{profile_id}/review",
            json={"decision": "suspended", "status_reason": "Compliance hold."},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )
    sup_detail = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz_id}/profile",
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()
    kyc_id = sup_detail["documents"][0]["id"]
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/documents/{kyc_id}/download-url",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 403
    )


def test_malicious_payloads_xss_url_schemes_and_like_wildcards(
    isolated_client, db_session
):
    """Reject javascript:/data: URLs and safely escape % / _ / whitespace in search."""
    admin_token = _create_admin_token(isolated_client, db_session)
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="xss_sup@khushi.in",
        legal_name="Safe URL Jewels",
        display_name="Safe URL",
        admin_token=admin_token,
    )

    # Unsafe website scheme rejected with 422
    bad_biz = isolated_client.post(
        "/api/v1/businesses",
        json={
            "account_type": "supplier",
            "legal_name": "Evil Scheme Ltd",
            "website": "javascript:alert(1)",
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert bad_biz.status_code == 422

    # Create a published diamond to test certification URL + LIKE wildcard escaping
    d_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json=_sample_diamond_payload("WILD-100"),
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert d_res.status_code == 201
    diamond_id = d_res.json()["id"]

    bad_cert = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
        json={
            "lab_name": "GIA",
            "certificate_number": "GIA-XSS-001",
            "verification_url": "data:text/html,<script>alert(1)</script>",
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert bad_cert.status_code == 422

    # Attach valid cert + media so the diamond can be submitted & published
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
            json={"lab_name": "GIA", "certificate_number": "GIA-WILD-100"},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 201
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
            data={"media_type": "image", "is_primary": "true", "sort_order": "0"},
            files={"file": ("wild.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32, "image/png")},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 201
    )

    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{diamond_id}/moderate",
            json={"decision": "published"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )

    # Literal '%' or '_' must NOT act as wildcard matching unrelated diamonds
    pct_res = isolated_client.get("/api/v1/diamonds?q=%25").json()
    assert pct_res["total"] == 0
    underscore_res = isolated_client.get("/api/v1/diamonds?q=____").json()
    assert underscore_res["total"] == 0
    # Whitespace-only q is ignored cleanly and returns published diamond
    ws_res = isolated_client.get("/api/v1/diamonds?q=%20%20%20").json()
    assert ws_res["total"] == 1
