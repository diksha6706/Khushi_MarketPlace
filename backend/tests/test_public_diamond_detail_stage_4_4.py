"""Stage 4.4: Public Diamond Detail Page backend security, demo isolation, and privacy tests."""

from decimal import Decimal
import json
import uuid

from app.core.config import get_settings
from app.models.business import BusinessAccount
from app.models.diamond import (
    Diamond,
    DiamondCertification,
    DiamondClarity,
    DiamondColor,
    DiamondFluorescence,
    DiamondGrade,
    DiamondListingStatus,
    DiamondMedia,
    DiamondMediaType,
    DiamondOrigin,
    DiamondShape,
    LabName,
)
from app.models.supplier import SupplierProfile, SupplierVerificationStatus
from tests.test_security_phase_d import (
    _create_admin_token,
    _register_and_login,
    _sample_diamond_payload,
    _setup_approved_supplier,
)


def _attach_cert_and_media(
    client, *, sup_token: str, biz_id: str, diamond_id: str, cert_number: str
) -> tuple[str, str]:
    cert_res = client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
        json={
            "lab_name": "GIA",
            "certificate_number": cert_number,
            "issue_date": "2026-02-01",
            "verification_url": f"https://www.gia.edu/report-check?reportno={cert_number}",
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert cert_res.status_code == 201, cert_res.text
    cert_id = cert_res.json()["id"]

    up_cert = client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications/{cert_id}/file",
        files={"file": (f"{cert_number.lower()}.pdf", b"%PDF-1.4\n%cert", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert up_cert.status_code == 200, up_cert.text

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    up_media = client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
        data={"media_type": "image", "is_primary": "true"},
        files={"file": (f"{cert_number.lower()}.png", png_bytes, "image/png")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert up_media.status_code == 201, up_media.text
    return cert_id, up_media.json()["id"]


def test_public_diamond_detail_privacy_storage_di_and_signed_urls(
    isolated_client, db_session
):
    """Published detail uses InMemoryS3Double DI, hides private supplier/storage fields, and signs assets."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="pub44_adm@khushi.in"
    )
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="pub44_private_sup@khushi.in",
        legal_name="Pub44 Heritage Exports",
        display_name="Heritage Atelier",
        admin_token=admin_token,
    )

    d1_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={
            **_sample_diamond_payload("PUB44-01"),
            "title": "1.88ct D IF Heritage Round",
            "description": "Triple-excellent solitaire graded by GIA.",
            "measurements_mm": "7.92 x 7.96 x 4.88",
            "table_pct": "57.0",
            "depth_pct": "61.4",
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]
    cert1_id, media1_id = _attach_cert_and_media(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        diamond_id=d1_id,
        cert_number="GIA-4401",
    )

    # Create a second stone so we can verify cross-diamond asset isolation
    d2_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={**_sample_diamond_payload("PUB44-02"), "title": "Second Stone"},
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]
    cert2_id, media2_id = _attach_cert_and_media(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        diamond_id=d2_id,
        cert_number="GIA-4402",
    )

    for did in (d1_id, d2_id):
        assert (
            isolated_client.post(
                f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{did}/submit",
                headers={"Authorization": f"Bearer {sup_token}"},
            ).status_code
            == 200
        )
        assert (
            isolated_client.post(
                f"/api/v1/admin/diamonds/{did}/moderate",
                json={"decision": "published"},
                headers={"Authorization": f"Bearer {admin_token}"},
            ).status_code
            == 200
        )

    # Public list & detail work without authentication and honor get_storage_service override
    list_res = isolated_client.get("/api/v1/diamonds")
    assert list_res.status_code == 200
    assert list_res.json()["total"] == 2
    for item in list_res.json()["items"]:
        assert "moderation_reason" not in item
        assert "is_demo" not in item

    detail_res = isolated_client.get(f"/api/v1/diamonds/{d1_id}")
    assert detail_res.status_code == 200
    body = detail_res.json()
    assert body["sku"] == "PUB44-01"
    assert body["supplier_display_name"] == "Heritage Atelier"
    assert body["measurements_mm"] == "7.92 x 7.96 x 4.88"
    assert body["media"][0]["access_url"] is not None
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in body["media"][0]["access_url"]
    assert body["certifications"][0]["download_url"] is not None
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in body["certifications"][0]["download_url"]

    # Ensure zero private supplier fields, storage keys, or moderation fields leak
    raw_json = json.dumps(body)
    assert "moderation_reason" not in body
    assert "is_demo" not in body
    assert "storage_key" not in raw_json
    assert "pub44_private_sup@khushi.in" not in raw_json
    assert "+919820012345" not in raw_json
    assert "27AABCS" not in raw_json
    assert "REG-" not in raw_json

    # Dedicated public signed URL endpoints succeed and verify diamond ownership
    m_url = isolated_client.get(f"/api/v1/diamonds/{d1_id}/media/{media1_id}/url")
    assert m_url.status_code == 200
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in m_url.json()["url"]

    c_url = isolated_client.get(f"/api/v1/diamonds/{d1_id}/certifications/{cert1_id}/url")
    assert c_url.status_code == 200
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in c_url.json()["url"]

    # Cross-diamond asset mismatch must fail with 404
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{d1_id}/media/{media2_id}/url"
        ).status_code
        == 404
    )
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{d1_id}/certifications/{cert2_id}/url"
        ).status_code
        == 404
    )


def test_public_detail_and_signed_assets_block_non_published_and_inactive_suppliers(
    isolated_client, db_session
):
    """Draft, pending, rejected, unavailable, suspended, and inactive supplier listings stay 404 publicly."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="blk44_adm@khushi.in"
    )
    sup_token, biz_id, profile_id = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="blk44_sup@khushi.in",
        legal_name="Blk44 Gems LLP",
        display_name="Blk44 Gems",
        admin_token=admin_token,
    )
    customer_token, _ = _register_and_login(
        isolated_client, email="blk44_cust@khushi.in", role="customer"
    )

    d_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={**_sample_diamond_payload("BLK44-01"), "title": "Lifecycle Guard Stone"},
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]
    cert_id, media_id = _attach_cert_and_media(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        diamond_id=d_id,
        cert_number="GIA-BLK-44",
    )

    def assert_publicly_blocked():
        assert isolated_client.get(f"/api/v1/diamonds/{d_id}").status_code == 404
        assert (
            isolated_client.get(
                f"/api/v1/diamonds/{d_id}",
                headers={"Authorization": f"Bearer {customer_token}"},
            ).status_code
            == 404
        )
        assert (
            isolated_client.get(
                f"/api/v1/diamonds/{d_id}/media/{media_id}/url"
            ).status_code
            == 404
        )
        assert (
            isolated_client.get(
                f"/api/v1/diamonds/{d_id}/certifications/{cert_id}/url"
            ).status_code
            == 404
        )

    # 1. Draft
    assert_publicly_blocked()

    # 2. Pending
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{d_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    assert_publicly_blocked()

    # 3. Rejected
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{d_id}/moderate",
            json={"decision": "rejected", "moderation_reason": "Needs clarity plot."},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )
    assert_publicly_blocked()

    # 4. Resubmit -> Publish -> Unavailable -> Restore
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{d_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{d_id}/moderate",
            json={"decision": "published"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )
    assert isolated_client.get(f"/api/v1/diamonds/{d_id}").status_code == 200

    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{d_id}/availability",
            json={"is_available": False},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    assert_publicly_blocked()

    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{d_id}/availability",
            json={"is_available": True},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    assert isolated_client.get(f"/api/v1/diamonds/{d_id}").status_code == 200

    # 5. Inactive BusinessAccount -> blocked
    biz = db_session.get(BusinessAccount, uuid.UUID(biz_id))
    biz.is_active = False
    db_session.commit()
    assert_publicly_blocked()

    biz.is_active = True
    db_session.commit()
    assert isolated_client.get(f"/api/v1/diamonds/{d_id}").status_code == 200

    # 6. Suspended SupplierProfile -> blocked
    assert (
        isolated_client.post(
            f"/api/v1/admin/suppliers/{profile_id}/review",
            json={"decision": "suspended", "status_reason": "Compliance check."},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )
    assert_publicly_blocked()

    # Nonexistent & malformed UUID checks
    assert (
        isolated_client.get(f"/api/v1/diamonds/{uuid.uuid4()}").status_code == 404
    )
    assert isolated_client.get("/api/v1/diamonds/not-a-uuid").status_code == 422


def test_public_detail_and_signed_assets_enforce_demo_isolation(
    isolated_client, db_session, monkeypatch
):
    """Demo listings remain hidden by default on detail & asset routes and always in production."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="demo44_adm@khushi.in"
    )
    _, _, profile_id = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="demo44_sup@khushi.in",
        legal_name="Demo44 Jewels",
        display_name="Demo44 Jewels",
        admin_token=admin_token,
    )
    profile = db_session.get(SupplierProfile, uuid.UUID(profile_id))
    assert profile is not None
    assert profile.verification_status == SupplierVerificationStatus.APPROVED

    demo_diamond = Diamond(
        supplier_profile_id=profile.id,
        sku="DEMO-44",
        title="2.15ct E VVS1 Demo Diamond",
        origin_type=DiamondOrigin.NATURAL,
        shape=DiamondShape.OVAL,
        carat=Decimal("2.150"),
        color=DiamondColor.E,
        clarity=DiamondClarity.VVS1,
        polish=DiamondGrade.EXCELLENT,
        symmetry=DiamondGrade.EXCELLENT,
        fluorescence=DiamondFluorescence.NONE,
        currency="INR",
        price_per_carat=Decimal("320000.0000"),
        total_price=Decimal("688000.00"),
        quantity_available=1,
        is_available=True,
        listing_status=DiamondListingStatus.PUBLISHED,
        is_demo=True,
    )
    db_session.add(demo_diamond)
    db_session.flush()

    demo_cert = DiamondCertification(
        diamond_id=demo_diamond.id,
        lab_name=LabName.GIA,
        certificate_number="GIA-DEMO-44",
        certificate_storage_provider="s3",
        certificate_bucket_name="khushi-private-test",
        certificate_storage_key=f"diamonds/{demo_diamond.id}/certs/demo.pdf",
        certificate_filename="demo.pdf",
        certificate_mime_type="application/pdf",
        certificate_size_bytes=200,
        certificate_sha256="0" * 64,
    )
    demo_media = DiamondMedia(
        diamond_id=demo_diamond.id,
        media_type=DiamondMediaType.IMAGE,
        storage_provider="s3",
        bucket_name="khushi-private-test",
        storage_key=f"diamonds/{demo_diamond.id}/media/demo.png",
        original_filename="demo.png",
        mime_type="image/png",
        file_size_bytes=200,
        sha256_checksum="0" * 64,
        is_primary=True,
    )
    db_session.add_all([demo_cert, demo_media])
    db_session.commit()

    # Default (include_demo omitted / false) blocks detail and asset endpoints
    assert (
        isolated_client.get(f"/api/v1/diamonds/{demo_diamond.id}").status_code == 404
    )
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{demo_diamond.id}/media/{demo_media.id}/url"
        ).status_code
        == 404
    )
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{demo_diamond.id}/certifications/{demo_cert.id}/url"
        ).status_code
        == 404
    )

    # Explicitly opted in works in non-production test mode
    assert (
        isolated_client.get(
            f"/api/v1/diamonds/{demo_diamond.id}?include_demo=true"
        ).status_code
        == 200
    )

    # Production ignores include_demo=true across detail and signed asset routes
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(
        "JWT_SECRET_KEY", "prod_test_key_with_at_least_32_characters_for_validation"
    )
    monkeypatch.setenv("CORS_ORIGINS", "https://khushidiamonds.example")
    monkeypatch.setenv("S3_ACCESS_KEY", "prod-test-access-key")
    monkeypatch.setenv("S3_SECRET_KEY", "prod-test-secret-key")
    get_settings.cache_clear()
    try:
        assert (
            isolated_client.get(
                f"/api/v1/diamonds/{demo_diamond.id}?include_demo=true"
            ).status_code
            == 404
        )
        assert (
            isolated_client.get(
                f"/api/v1/diamonds/{demo_diamond.id}/media/{demo_media.id}/url?include_demo=true"
            ).status_code
            == 404
        )
        assert (
            isolated_client.get(
                f"/api/v1/diamonds/{demo_diamond.id}/certifications/{demo_cert.id}/url?include_demo=true"
            ).status_code
            == 404
        )
    finally:
        monkeypatch.setenv("APP_ENV", "test")
        get_settings.cache_clear()
