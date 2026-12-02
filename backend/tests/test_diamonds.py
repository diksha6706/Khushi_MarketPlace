"""Backend automated tests for diamond CRUD, certifications, media, moderation, search, demo isolation, and suspension visibility."""

from decimal import Decimal
import uuid

from app.core.config import get_settings
from app.core.security import hash_password
from app.models.diamond import (
    Diamond,
    DiamondClarity,
    DiamondColor,
    DiamondFluorescence,
    DiamondGrade,
    DiamondListingStatus,
    DiamondOrigin,
    DiamondShape,
)
from app.models.supplier import SupplierProfile
from app.models.user import PlatformRole, User, UserStatus


def _setup_approved_supplier(
    client, db_session, *, email: str, legal_name: str, display_name: str, admin_token: str
) -> tuple[str, str, str]:
    """Register supplier, create business + profile + KYC, and approve via admin."""
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "DiamondPass1",
            "full_name": display_name,
            "role": "supplier",
        },
    )
    assert reg.status_code == 201
    token = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "DiamondPass1"},
    ).json()["access_token"]

    biz_id = client.post(
        "/api/v1/businesses",
        json={
            "account_type": "supplier",
            "legal_name": legal_name,
            "country": "IN",
            "default_currency": "INR",
        },
        headers={"Authorization": f"Bearer {token}"},
    ).json()["id"]

    prof_res = client.put(
        f"/api/v1/suppliers/businesses/{biz_id}/profile",
        json={
            "display_name": display_name,
            "origin_hub": "Mumbai BDB",
            "registration_number": f"REG-{uuid.uuid4().hex[:6]}",
            "tax_id": f"27AABC{uuid.uuid4().hex[:4].upper()}1Z1",
            "contact_email": email,
            "contact_phone": "+91 22 4000 9999",
            "city": "Mumbai",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert prof_res.status_code == 200
    profile_id = prof_res.json()["id"]

    doc_res = client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/documents",
        data={"document_type": "trade_license"},
        files={"file": ("license.pdf", b"%PDF-1.4\n%kyc", "application/pdf")},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert doc_res.status_code == 201

    assert (
        client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/submit",
            headers={"Authorization": f"Bearer {token}"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/admin/suppliers/{profile_id}/review",
            json={"decision": "approved"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )
    return token, biz_id, profile_id


def _create_admin_token(client, db_session, email: str = "moderator@khushi.in") -> str:
    admin = User(
        email=email,
        password_hash=hash_password("ModAdminPass1"),
        full_name="KHUSHI Moderator",
        role=PlatformRole.ADMIN,
        status=UserStatus.ACTIVE,
        is_email_verified=True,
    )
    db_session.add(admin)
    db_session.commit()
    return client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "ModAdminPass1"},
    ).json()["access_token"]


def test_diamond_crud_validation_and_permissions(isolated_client, db_session):
    admin_token = _create_admin_token(isolated_client, db_session)
    sup_a_token, biz_a_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="sup_a@khushi.in",
        legal_name="Alpha Gems Pvt Ltd",
        display_name="Alpha Gems",
        admin_token=admin_token,
    )
    sup_b_token, biz_b_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="sup_b@khushi.in",
        legal_name="Beta Gems Pvt Ltd",
        display_name="Beta Gems",
        admin_token=admin_token,
    )

    # Register a buyer-role member inside Supplier A
    isolated_client.post(
        "/api/v1/auth/register",
        json={
            "email": "viewer_a@khushi.in",
            "password": "ViewerPass1",
            "full_name": "Viewer A",
            "role": "supplier",
        },
    )
    viewer_token = isolated_client.post(
        "/api/v1/auth/login",
        json={"email": "viewer_a@khushi.in", "password": "ViewerPass1"},
    ).json()["access_token"]
    assert (
        isolated_client.post(
            f"/api/v1/businesses/{biz_a_id}/members",
            json={"email": "viewer_a@khushi.in", "member_role": "buyer"},
            headers={"Authorization": f"Bearer {sup_a_token}"},
        ).status_code
        == 201
    )

    # Round brilliant without cut grade is rejected (422)
    missing_cut = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_a_id}/diamonds",
        json={
            "sku": "ALP-001",
            "title": "1.25ct D IF Round",
            "origin_type": "natural",
            "shape": "round",
            "carat": "1.250",
            "color": "D",
            "clarity": "IF",
            "polish": "excellent",
            "symmetry": "excellent",
            "fluorescence": "none",
            "price_per_carat": "500000.0000",
        },
        headers={"Authorization": f"Bearer {sup_a_token}"},
    )
    assert missing_cut.status_code == 422

    # Valid Draft creation computes exact Decimal total_price
    create_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_a_id}/diamonds",
        json={
            "sku": "alp-001",
            "title": "1.25ct D IF Round Brilliant",
            "origin_type": "natural",
            "shape": "round",
            "carat": "1.250",
            "color": "D",
            "clarity": "IF",
            "cut": "ideal",
            "polish": "excellent",
            "symmetry": "excellent",
            "fluorescence": "none",
            "table_pct": "57.50",
            "depth_pct": "61.80",
            "currency": "INR",
            "price_per_carat": "500000.0000",
            "quantity_available": 1,
        },
        headers={"Authorization": f"Bearer {sup_a_token}"},
    )
    assert create_res.status_code == 201
    diamond = create_res.json()
    assert diamond["sku"] == "ALP-001"
    assert Decimal(diamond["total_price"]) == Decimal("625000.00")
    assert diamond["listing_status"] == "draft"
    diamond_id = diamond["id"]

    # Duplicate SKU for same supplier returns 409
    dup_sku = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_a_id}/diamonds",
        json={
            "sku": "ALP-001",
            "title": "Duplicate SKU Stone",
            "origin_type": "natural",
            "shape": "oval",
            "carat": "1.000",
            "color": "E",
            "clarity": "VVS1",
            "polish": "excellent",
            "symmetry": "excellent",
            "fluorescence": "none",
            "price_per_carat": "300000.0000",
        },
        headers={"Authorization": f"Bearer {sup_a_token}"},
    )
    assert dup_sku.status_code == 409

    # Buyer-role member can list inventory, but cannot create or update
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz_a_id}/diamonds",
            headers={"Authorization": f"Bearer {viewer_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.patch(
            f"/api/v1/suppliers/businesses/{biz_a_id}/diamonds/{diamond_id}",
            json={"title": "Unauthorized Edit"},
            headers={"Authorization": f"Bearer {viewer_token}"},
        ).status_code
        == 403
    )

    # Supplier B cannot modify Supplier A's diamond (404)
    assert (
        isolated_client.patch(
            f"/api/v1/suppliers/businesses/{biz_b_id}/diamonds/{diamond_id}",
            json={"title": "Cross-tenant Edit"},
            headers={"Authorization": f"Bearer {sup_b_token}"},
        ).status_code
        == 404
    )

    # Supplier A updates Draft price_per_carat -> total_price recalculates cleanly
    upd = isolated_client.patch(
        f"/api/v1/suppliers/businesses/{biz_a_id}/diamonds/{diamond_id}",
        json={"price_per_carat": "520000.0000"},
        headers={"Authorization": f"Bearer {sup_a_token}"},
    )
    assert upd.status_code == 200
    assert Decimal(upd.json()["total_price"]) == Decimal("650000.00")


def test_multi_certifications_and_media_uploads_and_validation(isolated_client, db_session):
    admin_token = _create_admin_token(isolated_client, db_session)
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="media_sup@khushi.in",
        legal_name="Luster House Pvt Ltd",
        display_name="Luster House",
        admin_token=admin_token,
    )

    diamond_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={
            "sku": "LUS-101",
            "title": "2.05ct E VVS2 Emerald Cut",
            "origin_type": "lab_grown",
            "shape": "emerald",
            "carat": "2.050",
            "color": "E",
            "clarity": "VVS2",
            "polish": "excellent",
            "symmetry": "very_good",
            "fluorescence": "faint",
            "price_per_carat": "95000.0000",
            "certifications": [
                {"lab_name": "IGI", "certificate_number": "LG-111222333"}
            ],
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]

    # Attach second certificate (multi-certificate support)
    cert2 = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
        json={"lab_name": "GCAL", "certificate_number": "GCAL-889900"},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert cert2.status_code == 201
    cert2_id = cert2.json()["id"]

    # Duplicate (lab_name, certificate_number) rejected with 409
    dup_cert = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
        json={"lab_name": "IGI", "certificate_number": "lg-111222333"},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert dup_cert.status_code == 409

    # Reject invalid certificate PDF bytes; accept valid PDF
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications/{cert2_id}/file",
            files={"file": ("cert.pdf", b"bad-bytes", "application/pdf")},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 400
    )
    cert_upload = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications/{cert2_id}/file",
        files={"file": ("gcal.pdf", b"%PDF-1.4\n%gcal", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert cert_upload.status_code == 200
    assert cert_upload.json()["has_file"] is True

    # Media validation: reject spoofed image & spoofed video; accept PNG, WEBP, and MP4
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
            data={"media_type": "image"},
            files={"file": ("fake.png", b"not-a-png", "image/png")},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 400
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
            data={"media_type": "video"},
            files={"file": ("fake.mp4", b"not-an-mp4-stream", "video/mp4")},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 400
    )

    img1 = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
        data={"media_type": "image", "is_primary": "true", "sort_order": "0"},
        files={"file": ("stone.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16, "image/png")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert img1.status_code == 201
    assert img1.json()["is_primary"] is True

    # MP4 magic bytes (size + 'ftyp' box)
    mp4_bytes = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 24
    vid1 = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
        data={"media_type": "video", "is_primary": "false", "sort_order": "1"},
        files={"file": ("spin360.mp4", mp4_bytes, "video/mp4")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert vid1.status_code == 201
    assert vid1.json()["media_type"] == "video"


def test_diamond_submission_moderation_availability_and_audit_trail(
    isolated_client, db_session
):
    admin_token = _create_admin_token(isolated_client, db_session)
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="mod_sup@khushi.in",
        legal_name="Moderation Gems LLP",
        display_name="Moderation Gems",
        admin_token=admin_token,
    )

    # Create draft without certificates -> submission fails
    diamond_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={
            "sku": "MOD-001",
            "title": "1.50ct F VS1 Cushion",
            "origin_type": "natural",
            "shape": "cushion",
            "carat": "1.500",
            "color": "F",
            "clarity": "VS1",
            "polish": "excellent",
            "symmetry": "excellent",
            "fluorescence": "none",
            "price_per_carat": "350000.0000",
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]

    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 400
    )

    # Admin cannot moderate an unsubmitted draft
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{diamond_id}/moderate",
            json={"decision": "published"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 409
    )

    # Attach cert + file + image, then submit
    cert = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
        json={"lab_name": "GIA", "certificate_number": "GIA-777888999"},
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()
    isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications/{cert['id']}/file",
        files={"file": ("gia.pdf", b"%PDF-1.4\n%gia", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    media = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
        data={"media_type": "image", "is_primary": "true"},
        files={"file": ("cushion.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 16, "image/jpeg")},
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()

    sub = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/submit",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert sub.status_code == 200
    assert sub.json()["listing_status"] == "pending"

    # Not yet visible in public catalogue while pending
    assert isolated_client.get("/api/v1/diamonds").json()["total"] == 0
    assert isolated_client.get(f"/api/v1/diamonds/{diamond_id}").status_code == 404

    # Non-admin blocked from admin diamond moderation
    assert (
        isolated_client.get(
            "/api/v1/admin/diamonds",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 403
    )

    # Reject without reason -> 422; reject with reason -> rejected
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{diamond_id}/moderate",
            json={"decision": "rejected"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 422
    )
    rej = isolated_client.post(
        f"/api/v1/admin/diamonds/{diamond_id}/moderate",
        json={
            "decision": "rejected",
            "moderation_reason": "Please include measurements_mm in listing specifications.",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert rej.status_code == 200
    assert rej.json()["diamond"]["listing_status"] == "rejected"

    # Supplier updates measurements and resubmits -> Admin publishes
    isolated_client.patch(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}",
        json={"measurements_mm": "6.85 x 6.72 x 4.41"},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/submit",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    pub = isolated_client.post(
        f"/api/v1/admin/diamonds/{diamond_id}/moderate",
        json={"decision": "published"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert pub.status_code == 200
    assert pub.json()["diamond"]["listing_status"] == "published"
    assert pub.json()["diamond"]["published_at"] is not None

    # Public catalogue & signed asset endpoints now return the published stone
    pub_list = isolated_client.get("/api/v1/diamonds")
    assert pub_list.status_code == 200
    assert pub_list.json()["total"] == 1
    assert isolated_client.get(f"/api/v1/diamonds/{diamond_id}").status_code == 200
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{diamond_id}/media/{media['id']}/url"
        ).status_code
        == 200
    )
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{diamond_id}/certifications/{cert['id']}/url"
        ).status_code
        == 200
    )

    # Toggle availability false -> unavailable (hidden publicly), then true -> published
    unavail = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/availability",
        json={"is_available": False},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert unavail.status_code == 200
    assert unavail.json()["listing_status"] == "unavailable"
    assert isolated_client.get("/api/v1/diamonds").json()["total"] == 0

    reavail = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/availability",
        json={"is_available": True},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert reavail.status_code == 200
    assert reavail.json()["listing_status"] == "published"
    assert isolated_client.get("/api/v1/diamonds").json()["total"] == 1

    # Verify audit history on admin detail
    admin_detail = isolated_client.get(
        f"/api/v1/admin/diamonds/{diamond_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).json()
    actions = [a["action"] for a in admin_detail["audit_history"]]
    for expected in (
        "diamond_created",
        "diamond_certification_added",
        "diamond_media_uploaded",
        "diamond_submitted",
        "diamond_moderated_rejected",
        "diamond_moderated_published",
        "diamond_availability_changed",
    ):
        assert expected in actions


def test_public_catalogue_search_filters_sorting_pagination_and_empty(
    isolated_client, db_session
):
    # Empty catalogue response
    empty = isolated_client.get("/api/v1/diamonds")
    assert empty.status_code == 200
    assert empty.json() == {
        "items": [],
        "total": 0,
        "page": 1,
        "page_size": 20,
        "total_pages": 1,
    }

    admin_token = _create_admin_token(isolated_client, db_session)
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="cat_sup@khushi.in",
        legal_name="Catalogue House Pvt Ltd",
        display_name="Catalogue House",
        admin_token=admin_token,
    )

    stones = [
        {
            "sku": "CAT-01",
            "title": "1.00ct D VVS1 Round Natural",
            "origin_type": "natural",
            "shape": "round",
            "carat": "1.000",
            "color": "D",
            "clarity": "VVS1",
            "cut": "ideal",
            "polish": "excellent",
            "symmetry": "excellent",
            "fluorescence": "none",
            "price_per_carat": "400000.0000",
            "certifications": [{"lab_name": "GIA", "certificate_number": "GIA-CAT-01"}],
        },
        {
            "sku": "CAT-02",
            "title": "2.50ct G VS1 Emerald Natural",
            "origin_type": "natural",
            "shape": "emerald",
            "carat": "2.500",
            "color": "G",
            "clarity": "VS1",
            "polish": "excellent",
            "symmetry": "very_good",
            "fluorescence": "faint",
            "price_per_carat": "300000.0000",
            "certifications": [{"lab_name": "HRD", "certificate_number": "HRD-CAT-02"}],
        },
        {
            "sku": "CAT-03",
            "title": "1.80ct E IF Oval Lab-Grown",
            "origin_type": "lab_grown",
            "shape": "oval",
            "carat": "1.800",
            "color": "E",
            "clarity": "IF",
            "polish": "excellent",
            "symmetry": "excellent",
            "fluorescence": "none",
            "price_per_carat": "80000.0000",
            "certifications": [{"lab_name": "IGI", "certificate_number": "IGI-CAT-03"}],
        },
    ]

    for payload in stones:
        did = isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
            json=payload,
            headers={"Authorization": f"Bearer {sup_token}"},
        ).json()["id"]
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{did}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        )
        isolated_client.post(
            f"/api/v1/admin/diamonds/{did}/moderate",
            json={"decision": "published"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )

    # Filter by origin_type
    lab = isolated_client.get("/api/v1/diamonds?origin_type=lab_grown").json()
    assert lab["total"] == 1
    assert lab["items"][0]["sku"] == "CAT-03"

    # Filter by shape, carat range, and lab_name
    filtered = isolated_client.get(
        "/api/v1/diamonds?shape=emerald&min_carat=2.0&lab_name=HRD"
    ).json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["sku"] == "CAT-02"

    # Search by certificate number in q
    cert_q = isolated_client.get("/api/v1/diamonds?q=GIA-CAT-01").json()
    assert cert_q["total"] == 1
    assert cert_q["items"][0]["sku"] == "CAT-01"

    # Price filter & sorting
    by_price_asc = isolated_client.get("/api/v1/diamonds?sort_by=price_asc").json()
    assert [i["sku"] for i in by_price_asc["items"]] == ["CAT-03", "CAT-01", "CAT-02"]

    by_carat_desc = isolated_client.get("/api/v1/diamonds?sort_by=carat_desc").json()
    assert [i["sku"] for i in by_carat_desc["items"]] == ["CAT-02", "CAT-03", "CAT-01"]

    # Pagination
    p1 = isolated_client.get("/api/v1/diamonds?sort_by=price_asc&page=1&page_size=2").json()
    p2 = isolated_client.get("/api/v1/diamonds?sort_by=price_asc&page=2&page_size=2").json()
    assert p1["total"] == 3
    assert p1["total_pages"] == 2
    assert len(p1["items"]) == 2
    assert len(p2["items"]) == 1
    assert p2["items"][0]["sku"] == "CAT-02"


def test_demo_isolation_and_suspended_supplier_listing_visibility(
    isolated_client, db_session, monkeypatch
):
    admin_token = _create_admin_token(isolated_client, db_session)
    sup_token, biz_id, profile_id = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="iso_sup@khushi.in",
        legal_name="Isolation Gems Pvt Ltd",
        display_name="Isolation Gems",
        admin_token=admin_token,
    )

    # Publish one live production stone
    live_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={
            "sku": "LIVE-01",
            "title": "1.10ct D VVS2 Round Live",
            "origin_type": "natural",
            "shape": "round",
            "carat": "1.100",
            "color": "D",
            "clarity": "VVS2",
            "cut": "ideal",
            "polish": "excellent",
            "symmetry": "excellent",
            "fluorescence": "none",
            "price_per_carat": "410000.0000",
            "certifications": [{"lab_name": "GIA", "certificate_number": "GIA-LIVE-01"}],
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]
    isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{live_id}/submit",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    isolated_client.post(
        f"/api/v1/admin/diamonds/{live_id}/moderate",
        json={"decision": "published"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )

    # Insert an explicitly flagged demo stone directly in test DB
    supplier_profile = db_session.get(SupplierProfile, uuid.UUID(profile_id))
    assert supplier_profile is not None
    demo_stone = Diamond(
        supplier_profile_id=supplier_profile.id,
        sku="DEMO-01",
        title="2.00ct E VVS1 Demo Diamond",
        origin_type=DiamondOrigin.NATURAL,
        shape=DiamondShape.OVAL,
        carat=Decimal("2.000"),
        color=DiamondColor.E,
        clarity=DiamondClarity.VVS1,
        polish=DiamondGrade.EXCELLENT,
        symmetry=DiamondGrade.EXCELLENT,
        fluorescence=DiamondFluorescence.NONE,
        currency="INR",
        price_per_carat=Decimal("300000.0000"),
        total_price=Decimal("600000.00"),
        quantity_available=1,
        is_available=True,
        listing_status=DiamondListingStatus.PUBLISHED,
        is_demo=True,
    )
    db_session.add(demo_stone)
    db_session.commit()

    # By default, demo listing is excluded from catalogue
    default_cat = isolated_client.get("/api/v1/diamonds").json()
    assert default_cat["total"] == 1
    assert default_cat["items"][0]["sku"] == "LIVE-01"

    # In test/dev, include_demo=true returns demo alongside live
    with_demo = isolated_client.get("/api/v1/diamonds?include_demo=true").json()
    assert with_demo["total"] == 2

    # In production mode, include_demo=true is ignored and demo stays isolated
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    try:
        prod_cat = isolated_client.get("/api/v1/diamonds?include_demo=true").json()
        assert prod_cat["total"] == 1
        assert prod_cat["items"][0]["sku"] == "LIVE-01"
    finally:
        monkeypatch.setenv("APP_ENV", "test")
        get_settings.cache_clear()

    # Suspending supplier immediately hides their published listings from public catalogue
    assert (
        isolated_client.post(
            f"/api/v1/admin/suppliers/{profile_id}/review",
            json={
                "decision": "suspended",
                "status_reason": "Suspending supplier during verification audit.",
            },
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )

    after_suspend = isolated_client.get("/api/v1/diamonds").json()
    assert after_suspend["total"] == 0
    assert isolated_client.get(f"/api/v1/diamonds/{live_id}").status_code == 404

    # Admin cannot re-publish a listing belonging to a suspended supplier
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{live_id}/moderate",
            json={"decision": "published"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 409
    )
