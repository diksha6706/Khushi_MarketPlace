"""Stage 4.3: Admin Diamond Moderation backend API, transition, search, RBAC, and signed asset tests."""

import json

from tests.test_security_phase_d import (
    _create_admin_token,
    _register_and_login,
    _sample_diamond_payload,
    _setup_approved_supplier,
)


def _create_cert_and_media_and_submit(
    client,
    *,
    sup_token: str,
    biz_id: str,
    diamond_id: str,
    cert_number: str,
) -> tuple[str, str]:
    cert_res = client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
        json={
            "lab_name": "GIA",
            "certificate_number": cert_number,
            "issue_date": "2026-01-15",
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
    media_id = up_media.json()["id"]

    sub_res = client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/submit",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert sub_res.status_code == 200, sub_res.text
    return cert_id, media_id


def test_admin_diamond_queue_origin_and_escaped_search_filters(
    isolated_client, db_session
):
    """Admin moderation queue filters by status, origin_type, and escaped q fields."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="mod_filter_adm@khushi.in"
    )
    sup_nat_token, biz_nat_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="mod_nat_sup@khushi.in",
        legal_name="Royal Cut Jewels Pvt Ltd",
        display_name="Royal Cut Atelier",
        admin_token=admin_token,
    )
    sup_lab_token, biz_lab_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="mod_lab_sup@khushi.in",
        legal_name="Aura Lab Diamonds Pvt Ltd",
        display_name="Aura Lab Works",
        admin_token=admin_token,
    )

    nat_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_nat_id}/diamonds",
        json={
            **_sample_diamond_payload("SKU-NAT-43"),
            "title": "1.75ct D IF Natural Oval",
            "origin_type": "natural",
            "shape": "oval",
            "cut": None,
        },
        headers={"Authorization": f"Bearer {sup_nat_token}"},
    )
    assert nat_res.status_code == 201
    nat_id = nat_res.json()["id"]
    _create_cert_and_media_and_submit(
        isolated_client,
        sup_token=sup_nat_token,
        biz_id=biz_nat_id,
        diamond_id=nat_id,
        cert_number="GIA-43001",
    )

    lab_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_lab_id}/diamonds",
        json={
            **_sample_diamond_payload("SKU-LAB-43"),
            "title": "2.25ct E VVS1 Lab Cushion",
            "origin_type": "lab_grown",
            "shape": "cushion",
            "cut": None,
        },
        headers={"Authorization": f"Bearer {sup_lab_token}"},
    )
    assert lab_res.status_code == 201
    lab_id = lab_res.json()["id"]
    _create_cert_and_media_and_submit(
        isolated_client,
        sup_token=sup_lab_token,
        biz_id=biz_lab_id,
        diamond_id=lab_id,
        cert_number="IGI-43002",
    )

    # Draft diamond must not show in pending queue
    draft_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_nat_id}/diamonds",
        json={**_sample_diamond_payload("SKU-DRAFT-43"), "title": "Draft Only Stone"},
        headers={"Authorization": f"Bearer {sup_nat_token}"},
    )
    assert draft_res.status_code == 201

    pending = isolated_client.get(
        "/api/v1/admin/diamonds?listing_status=pending",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).json()
    assert pending["total"] == 2
    assert {item["sku"] for item in pending["items"]} == {"SKU-NAT-43", "SKU-LAB-43"}

    nat_only = isolated_client.get(
        "/api/v1/admin/diamonds?listing_status=pending&origin_type=natural",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).json()
    assert nat_only["total"] == 1
    assert nat_only["items"][0]["sku"] == "SKU-NAT-43"

    lab_only = isolated_client.get(
        "/api/v1/admin/diamonds?listing_status=pending&origin_type=lab_grown",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).json()
    assert lab_only["total"] == 1
    assert lab_only["items"][0]["sku"] == "SKU-LAB-43"

    # Search by SKU, title, supplier display_name, and certificate_number
    for q_term, expected_sku in [
        ("SKU-LAB-43", "SKU-LAB-43"),
        ("Natural%20Oval", "SKU-NAT-43"),
        ("Aura%20Lab", "SKU-LAB-43"),
        ("GIA-43001", "SKU-NAT-43"),
    ]:
        search_res = isolated_client.get(
            f"/api/v1/admin/diamonds?q={q_term}",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert search_res.status_code == 200
        payload = search_res.json()
        assert payload["total"] == 1
        assert payload["items"][0]["sku"] == expected_sku

    # LIKE wildcards '%' and '_' must be escaped strictly
    for wildcard in ["%25", "_"]:
        wild_res = isolated_client.get(
            f"/api/v1/admin/diamonds?q={wildcard}",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).json()
        assert wild_res["total"] == 0

    # Whitespace-only query ignored cleanly
    ws_res = isolated_client.get(
        "/api/v1/admin/diamonds?listing_status=pending&q=%20%20%20",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).json()
    assert ws_res["total"] == 2


def test_admin_diamond_moderation_rbac_and_status_transition_matrix(
    isolated_client, db_session
):
    """Enforces admin-only RBAC, strict transition matrix, supplier re-submission, and suspension blocks."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="mod_rbac_adm@khushi.in"
    )
    customer_token, _ = _register_and_login(
        isolated_client, email="mod_cust@khushi.in", role="customer"
    )
    sup_token, biz_id, sup_profile_id = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="mod_rbac_sup@khushi.in",
        legal_name="Moderation Matrix Exports",
        display_name="Moderation Matrix",
        admin_token=admin_token,
    )

    draft_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={**_sample_diamond_payload("MAT-43"), "title": "1.60ct D VVS1 Matrix Round"},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert draft_res.status_code == 201
    diamond_id = draft_res.json()["id"]

    # Non-admin blocked from admin endpoints
    for non_admin in (customer_token, sup_token):
        assert (
            isolated_client.get(
                "/api/v1/admin/diamonds",
                headers={"Authorization": f"Bearer {non_admin}"},
            ).status_code
            == 403
        )
        assert (
            isolated_client.get(
                f"/api/v1/admin/diamonds/{diamond_id}",
                headers={"Authorization": f"Bearer {non_admin}"},
            ).status_code
            == 403
        )
        assert (
            isolated_client.post(
                f"/api/v1/admin/diamonds/{diamond_id}/moderate",
                json={"decision": "published", "moderation_reason": "Trying bypass"},
                headers={"Authorization": f"Bearer {non_admin}"},
            ).status_code
            == 403
        )

    # Supplier cannot self-publish via PATCH
    patch_self_pub = isolated_client.patch(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}",
        json={"listing_status": "published"},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    # Extra field rejected (extra='forbid') or ignored; status must remain draft
    assert patch_self_pub.status_code in (200, 422)
    check_draft = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}",
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()
    assert check_draft["listing_status"] == "draft"

    # DRAFT cannot be moderated by admin (409)
    for decision in ("published", "rejected", "unavailable"):
        reason = "Reason provided" if decision == "rejected" else None
        draft_mod = isolated_client.post(
            f"/api/v1/admin/diamonds/{diamond_id}/moderate",
            json={"decision": decision, "moderation_reason": reason},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert draft_mod.status_code == 409

    # Attach assets & submit -> PENDING
    cert_id, media_id = _create_cert_and_media_and_submit(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        diamond_id=diamond_id,
        cert_number="GIA-MAT-43",
    )

    # Non-admin blocked from admin signed asset URLs too
    for non_admin in (customer_token, sup_token):
        assert (
            isolated_client.get(
                f"/api/v1/admin/diamonds/{diamond_id}/certifications/{cert_id}/url",
                headers={"Authorization": f"Bearer {non_admin}"},
            ).status_code
            == 403
        )
        assert (
            isolated_client.get(
                f"/api/v1/admin/diamonds/{diamond_id}/media/{media_id}/url",
                headers={"Authorization": f"Bearer {non_admin}"},
            ).status_code
            == 403
        )

    # Missing / too short rejection reason -> 422
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{diamond_id}/moderate",
            json={"decision": "rejected", "moderation_reason": "bad"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 422
    )

    # PENDING -> REJECTED
    rej_res = isolated_client.post(
        f"/api/v1/admin/diamonds/{diamond_id}/moderate",
        json={
            "decision": "rejected",
            "moderation_reason": "Certificate scan resolution is too low.",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert rej_res.status_code == 200
    assert rej_res.json()["diamond"]["listing_status"] == "rejected"
    assert rej_res.json()["diamond"]["is_available"] is False

    # Public catalogue stays hidden while rejected
    assert isolated_client.get(f"/api/v1/diamonds/{diamond_id}").status_code == 404

    # REJECTED cannot be published or re-moderated directly without supplier resubmission (409)
    for decision in ("published", "rejected", "unavailable"):
        reason = "Still rejected" if decision == "rejected" else None
        bypass_attempt = isolated_client.post(
            f"/api/v1/admin/diamonds/{diamond_id}/moderate",
            json={"decision": decision, "moderation_reason": reason},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert bypass_attempt.status_code == 409

    # Supplier edits & resubmits -> PENDING
    assert (
        isolated_client.patch(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}",
            json={"title": "1.60ct D VVS1 Matrix Round Verified"},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )

    # Admin approves -> PUBLISHED -> visible in public catalogue
    pub_res = isolated_client.post(
        f"/api/v1/admin/diamonds/{diamond_id}/moderate",
        json={"decision": "published", "moderation_reason": "Specs and GIA match."},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert pub_res.status_code == 200
    assert pub_res.json()["diamond"]["listing_status"] == "published"
    assert pub_res.json()["diamond"]["is_available"] is True
    assert isolated_client.get(f"/api/v1/diamonds/{diamond_id}").status_code == 200

    # Duplicate publish -> 409
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{diamond_id}/moderate",
            json={"decision": "published"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 409
    )

    # PUBLISHED -> UNAVAILABLE -> hidden from public catalogue
    unavail_res = isolated_client.post(
        f"/api/v1/admin/diamonds/{diamond_id}/moderate",
        json={"decision": "unavailable", "moderation_reason": "Temporary audit hold."},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert unavail_res.status_code == 200
    assert unavail_res.json()["diamond"]["listing_status"] == "unavailable"
    assert unavail_res.json()["diamond"]["is_available"] is False
    assert isolated_client.get(f"/api/v1/diamonds/{diamond_id}").status_code == 404

    # Duplicate unavailable -> 409
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{diamond_id}/moderate",
            json={"decision": "unavailable"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 409
    )

    # Suspended supplier's listing cannot be approved/published -> 409
    suspend_res = isolated_client.post(
        f"/api/v1/admin/suppliers/{sup_profile_id}/review",
        json={"decision": "suspended", "status_reason": "Compliance review hold."},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert suspend_res.status_code == 200

    blocked_pub = isolated_client.post(
        f"/api/v1/admin/diamonds/{diamond_id}/moderate",
        json={"decision": "published"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert blocked_pub.status_code == 409


def test_admin_signed_asset_urls_isolation_and_audit_history(
    isolated_client, db_session
):
    """Short-lived signed asset URLs verify ownership, avoid raw storage keys, and record audit logs."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="mod_assets_adm@khushi.in"
    )
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="mod_assets_sup@khushi.in",
        legal_name="Signed Asset Gems LLP",
        display_name="Signed Asset Gems",
        admin_token=admin_token,
    )

    d1_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={**_sample_diamond_payload("ASSET-A"), "title": "Asset Stone A"},
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]
    cert1_id, media1_id = _create_cert_and_media_and_submit(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        diamond_id=d1_id,
        cert_number="GIA-ASSET-A",
    )

    d2_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={**_sample_diamond_payload("ASSET-B"), "title": "Asset Stone B"},
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]
    cert2_id, media2_id = _create_cert_and_media_and_submit(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        diamond_id=d2_id,
        cert_number="GIA-ASSET-B",
    )

    detail_res = isolated_client.get(
        f"/api/v1/admin/diamonds/{d1_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert detail_res.status_code == 200
    raw_detail = json.dumps(detail_res.json())
    assert "storage_key" not in raw_detail
    assert "s3.amazonaws.com" not in raw_detail

    cert_url_res = isolated_client.get(
        f"/api/v1/admin/diamonds/{d1_id}/certifications/{cert1_id}/url",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert cert_url_res.status_code == 200
    cert_url_data = cert_url_res.json()
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in cert_url_data["url"]
    assert cert_url_data["mime_type"] == "application/pdf"
    assert cert_url_data["expires_in"] > 0

    media_url_res = isolated_client.get(
        f"/api/v1/admin/diamonds/{d1_id}/media/{media1_id}/url",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert media_url_res.status_code == 200
    media_url_data = media_url_res.json()
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in media_url_data["url"]
    assert media_url_data["mime_type"] == "image/png"

    # Cross-diamond asset mismatch must fail closed with 404
    assert (
        isolated_client.get(
            f"/api/v1/admin/diamonds/{d1_id}/certifications/{cert2_id}/url",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 404
    )
    assert (
        isolated_client.get(
            f"/api/v1/admin/diamonds/{d1_id}/media/{media2_id}/url",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 404
    )

    # Approve d1 and verify audit history includes moderation entry with actor_email
    mod_res = isolated_client.post(
        f"/api/v1/admin/diamonds/{d1_id}/moderate",
        json={"decision": "published"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert mod_res.status_code == 200
    audit_actions = [entry["action"] for entry in mod_res.json()["audit_history"]]
    assert "diamond_moderated_published" in audit_actions
    mod_entry = next(
        e
        for e in mod_res.json()["audit_history"]
        if e["action"] == "diamond_moderated_published"
    )
    assert mod_entry["actor_email"] == "mod_assets_adm@khushi.in"
    assert mod_entry["details"]["decision"] == "published"

    # Reject d2 and verify rejection reason is recorded in audit history
    rej_res = isolated_client.post(
        f"/api/v1/admin/diamonds/{d2_id}/moderate",
        json={
            "decision": "rejected",
            "moderation_reason": "Mismatched pavilion measurements.",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert rej_res.status_code == 200
    rej_entry = next(
        e
        for e in rej_res.json()["audit_history"]
        if e["action"] == "diamond_moderated_rejected"
    )
    assert rej_entry["actor_email"] == "mod_assets_adm@khushi.in"
    assert (
        rej_entry["details"]["moderation_reason"]
        == "Mismatched pavilion measurements."
    )
