"""Phase D: API edge cases, validation boundaries, 404/422, conflicts, and atomicity."""

import uuid

from app.core.storage import get_storage_service
from app.main import app
from tests.test_security_phase_d import (
    _create_admin_token,
    _register_and_login,
    _sample_diamond_payload,
    _setup_approved_supplier,
)


def test_missing_resources_404_and_invalid_uuids_422(isolated_client, db_session):
    """Verify 404 for nonexistent UUIDs and 422 for malformed UUIDs across routes."""
    admin_token = _create_admin_token(isolated_client, db_session)
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="edge404@khushi.in",
        legal_name="Edge 404 Jewels",
        display_name="Edge 404",
        admin_token=admin_token,
    )
    missing_id = str(uuid.uuid4())

    # 404 on nonexistent UUIDs
    assert isolated_client.get(f"/api/v1/diamonds/{missing_id}").status_code == 404
    assert (
        isolated_client.get(
            f"/api/v1/businesses/{missing_id}",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 404
    )
    assert (
        isolated_client.get(
            f"/api/v1/documents/{missing_id}/download-url",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 404
    )
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/documents/{missing_id}/download-url",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 404
    )
    assert (
        isolated_client.get(
            f"/api/v1/admin/businesses/{missing_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 404
    )
    assert (
        isolated_client.patch(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{missing_id}",
            json={"title": "Missing"},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 404
    )

    # 422 on malformed UUIDs
    assert isolated_client.get("/api/v1/diamonds/not-a-uuid").status_code == 422
    assert (
        isolated_client.get(
            "/api/v1/businesses/not-a-uuid",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 422
    )
    assert (
        isolated_client.get(
            "/api/v1/documents/not-a-uuid/download-url",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 422
    )


def test_patch_null_required_fields_and_invalid_update_currency(
    isolated_client, db_session
):
    """Explicit null in PATCH payloads and invalid PATCH currency must return 422, not 500."""
    admin_token = _create_admin_token(isolated_client, db_session)
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="patch_null@khushi.in",
        legal_name="Patch Null Jewels",
        display_name="Patch Null",
        admin_token=admin_token,
    )

    # Onboarding PATCH with explicit null for required legal_name / country
    null_biz = isolated_client.patch(
        f"/api/v1/businesses/{biz_id}/onboarding",
        json={"legal_name": None},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert null_biz.status_code == 422

    # Diamond PATCH with explicit null for required carat / title / price_per_carat and invalid currency
    d_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json=_sample_diamond_payload("PATCH-1"),
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert d_res.status_code == 201
    diamond_id = d_res.json()["id"]

    for bad_patch in (
        {"carat": None},
        {"price_per_carat": None},
        {"title": None},
        {"currency": "123"},
    ):
        res = isolated_client.patch(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}",
            json=bad_patch,
            headers={"Authorization": f"Bearer {sup_token}"},
        )
        assert res.status_code == 422, f"Expected 422 for {bad_patch}, got {res.status_code}"


def test_numeric_bounds_and_decimal_overflow_validation(isolated_client, db_session):
    """Oversized, zero, or negative decimals must return 422 rather than 500 DataError."""
    admin_token = _create_admin_token(isolated_client, db_session)
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="bounds@khushi.in",
        legal_name="Bounds Jewels",
        display_name="Bounds",
        admin_token=admin_token,
    )

    for bad_fields in (
        {"carat": "0"},
        {"carat": "-1.000"},
        {"carat": "101.000"},
        {"price_per_carat": "0"},
        {"price_per_carat": "99999999999.0000"},  # exceeds Numeric(14, 4)
        {"total_price": "9999999999999.00"},  # exceeds Numeric(14, 2)
        {"table_pct": "105.0"},
    ):
        payload = {**_sample_diamond_payload("BND-1"), **bad_fields}
        res = isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
            json=payload,
            headers={"Authorization": f"Bearer {sup_token}"},
        )
        assert res.status_code == 422, f"Expected 422 for {bad_fields}, got {res.status_code}"


def test_catalogue_filter_sort_and_pagination_boundaries(isolated_client):
    """Verify inverted min/max ranges, invalid sort_by, and pagination bounds."""
    assert isolated_client.get("/api/v1/diamonds?page=0").status_code == 422
    assert isolated_client.get("/api/v1/diamonds?page_size=0").status_code == 422
    assert isolated_client.get("/api/v1/diamonds?page_size=51").status_code == 422
    assert isolated_client.get("/api/v1/diamonds?sort_by=invalid_sort").status_code == 422
    assert (
        isolated_client.get("/api/v1/diamonds?min_carat=3.0&max_carat=1.0").status_code
        == 422
    )
    assert (
        isolated_client.get("/api/v1/diamonds?min_price=500000&max_price=100000").status_code
        == 422
    )

    beyond = isolated_client.get("/api/v1/diamonds?page=99&page_size=10")
    assert beyond.status_code == 200
    assert beyond.json()["items"] == []
    assert beyond.json()["page"] == 99
    assert beyond.json()["total"] == 0


def test_conflicting_state_transitions_and_duplicate_requests(
    isolated_client, db_session
):
    """Verify duplicate certs, double-submit, and invalid transitions return 409/400."""
    admin_token = _create_admin_token(isolated_client, db_session)
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="conflict@khushi.in",
        legal_name="Conflict Jewels",
        display_name="Conflict",
        admin_token=admin_token,
    )

    d_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json=_sample_diamond_payload("CONF-1"),
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert d_res.status_code == 201
    diamond_id = d_res.json()["id"]

    # Duplicate certification (lab_name, certificate_number) returns 409
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
            json={"lab_name": "GIA", "certificate_number": "GIA-DUP-101"},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 201
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
            json={"lab_name": "GIA", "certificate_number": "gia-dup-101"},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 409
    )

    # Double submit diamond returns 409
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 409
    )


def test_db_failure_rollback_and_storage_atomicity(
    isolated_client, storage_double, monkeypatch
):
    """If DB commit fails during document upload, rollback DB and delete uploaded S3 object."""
    buyer_token, _ = _register_and_login(
        isolated_client, email="atomic_buyer@khushi.in", role="customer"
    )
    biz_res = isolated_client.post(
        "/api/v1/businesses",
        json={"account_type": "b2b_buyer", "legal_name": "Atomic Jewels"},
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert biz_res.status_code == 201
    biz_id = biz_res.json()["id"]

    from app.services import document_service

    def _fail_audit(*args, **kwargs):
        raise RuntimeError("Simulated DB failure after S3 put")

    monkeypatch.setattr(document_service, "record_audit_event", _fail_audit)

    # Ensure TestClient doesn't re-raise or catch cleanly
    try:
        isolated_client.post(
            f"/api/v1/businesses/{biz_id}/documents",
            data={"document_type": "business_registration"},
            files={"file": ("atomic.pdf", b"%PDF-1.4\n%atomic", "application/pdf")},
            headers={"Authorization": f"Bearer {buyer_token}"},
        )
    except RuntimeError:
        pass

    # Storage double must have rolled back (deleted) the uploaded object
    assert storage_double.objects == {}
    # No orphaned Document row in DB
    docs = isolated_client.get(
        f"/api/v1/businesses/{biz_id}/documents",
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert docs.status_code == 200
    assert docs.json() == []
