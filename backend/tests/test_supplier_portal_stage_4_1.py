"""Stage 4.1: Supplier Verification Portal backend API & security tests."""

from tests.test_security_phase_d import _create_admin_token, _register_and_login


def _create_supplier_business(client, token: str, legal_name: str = "Surat Crown Pvt Ltd") -> str:
    res = client.post(
        "/api/v1/businesses",
        json={"account_type": "supplier", "legal_name": legal_name},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _save_complete_supplier_profile(client, token: str, biz_id: str, display_name: str = "Surat Crown"):
    res = client.put(
        f"/api/v1/suppliers/businesses/{biz_id}/profile",
        json={
            "display_name": display_name,
            "years_in_business": 14,
            "origin_hub": "Surat",
            "specialties": "Natural & Lab-Grown Solitaires",
            "trade_membership_body": "GJEPC",
            "trade_membership_number": "GJEPC-4100",
            "registration_number": "CIN-U36911GJ2012PTC001",
            "tax_id": "24AABCS1122K1Z9",
            "contact_email": "kyc@suratcrown.in",
            "contact_phone": "+919825011223",
            "address_line1": "12 Diamond Nagar, Varachha",
            "city": "Surat",
            "state": "Gujarat",
            "postal_code": "395006",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_supplier_kyc_delete_db_first_and_storage_failure_reporting(
    isolated_client, storage_double, monkeypatch
):
    """DB deletion commits before storage cleanup; storage failure logs orphan and warns."""
    sup_token, _ = _register_and_login(
        isolated_client, email="del_sup@khushi.in", role="supplier"
    )
    biz_id = _create_supplier_business(isolated_client, sup_token)
    profile = _save_complete_supplier_profile(isolated_client, sup_token, biz_id)
    assert profile["address_line1"] == "12 Diamond Nagar, Varachha"
    assert profile["postal_code"] == "395006"

    # Normal delete succeeds cleanly (200, db_deleted=True, storage_deleted=True)
    up1 = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/documents",
        data={"document_type": "trade_license"},
        files={"file": ("doc1.pdf", b"%PDF-1.4\n%doc1", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert up1.status_code == 201
    doc1_id = up1.json()["id"]
    assert len(storage_double.objects) == 1

    del1 = isolated_client.delete(
        f"/api/v1/suppliers/businesses/{biz_id}/documents/{doc1_id}",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert del1.status_code == 200
    assert del1.json()["db_deleted"] is True
    assert del1.json()["storage_deleted"] is True
    assert del1.json()["warning"] is None
    assert storage_double.objects == {}

    # Upload second document, simulate storage delete failure -> DB commits, 202 returned + orphan logged
    up2 = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/documents",
        data={"document_type": "gst_pan_kyc"},
        files={"file": ("doc2.pdf", b"%PDF-1.4\n%doc2", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert up2.status_code == 201
    doc2_id = up2.json()["id"]

    def _boom_delete(*, storage_key: str):
        raise RuntimeError("Simulated S3 outage during delete")

    monkeypatch.setattr(storage_double, "delete_object", _boom_delete)

    del2 = isolated_client.delete(
        f"/api/v1/suppliers/businesses/{biz_id}/documents/{doc2_id}",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert del2.status_code == 202
    body = del2.json()
    assert body["db_deleted"] is True
    assert body["storage_deleted"] is False
    assert "orphan" in body["warning"].lower()

    # DB row is definitely gone (404), and orphan audit event is recorded
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/documents/{doc2_id}/download-url",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 404
    )
    detail = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz_id}/profile",
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()
    actions = [entry["action"] for entry in detail["audit_history"]]
    assert "supplier_kyc_deleted" in actions
    assert "supplier_kyc_storage_orphan_logged" in actions


def test_supplier_submitted_pending_locks_profile_upload_delete_and_resubmit(
    isolated_client,
):
    """Submitted pending supplier application locks profile, KYC upload/delete, and double submit."""
    sup_token, _ = _register_and_login(
        isolated_client, email="lock_sup@khushi.in", role="supplier"
    )
    biz_id = _create_supplier_business(isolated_client, sup_token)
    _save_complete_supplier_profile(isolated_client, sup_token, biz_id)

    up = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/documents",
        data={"document_type": "trade_license"},
        files={"file": ("license.pdf", b"%PDF-1.4\n%lic", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert up.status_code == 201
    doc_id = up.json()["id"]

    sub = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/submit",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert sub.status_code == 200

    # All mutations must return 409 while submitted pending review
    assert (
        isolated_client.put(
            f"/api/v1/suppliers/businesses/{biz_id}/profile",
            json={"display_name": "Changed After Submit"},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 409
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/documents",
            data={"document_type": "gst_pan_kyc"},
            files={"file": ("extra.pdf", b"%PDF-1.4\n%ext", "application/pdf")},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 409
    )
    assert (
        isolated_client.delete(
            f"/api/v1/suppliers/businesses/{biz_id}/documents/{doc_id}",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 409
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 409
    )


def test_supplier_portal_buyer_and_cross_tenant_permissions(isolated_client):
    """Verify BUYER restrictions and cross-tenant isolation on supplier KYC delete/upload/submit."""
    owner_token, _ = _register_and_login(
        isolated_client, email="perm_owner@khushi.in", role="supplier"
    )
    mgr_token, _ = _register_and_login(
        isolated_client, email="perm_mgr@khushi.in", role="supplier"
    )
    buyer_token, _ = _register_and_login(
        isolated_client, email="perm_buyer@khushi.in", role="supplier"
    )
    outsider_token, _ = _register_and_login(
        isolated_client, email="perm_out@khushi.in", role="supplier"
    )

    biz_id = _create_supplier_business(isolated_client, owner_token)
    assert (
        isolated_client.post(
            f"/api/v1/businesses/{biz_id}/members",
            json={"email": "perm_mgr@khushi.in", "member_role": "manager"},
            headers={"Authorization": f"Bearer {owner_token}"},
        ).status_code
        == 201
    )
    assert (
        isolated_client.post(
            f"/api/v1/businesses/{biz_id}/members",
            json={"email": "perm_buyer@khushi.in", "member_role": "buyer"},
            headers={"Authorization": f"Bearer {owner_token}"},
        ).status_code
        == 201
    )

    _save_complete_supplier_profile(isolated_client, mgr_token, biz_id)
    up = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/documents",
        data={"document_type": "trade_license"},
        files={"file": ("lic.pdf", b"%PDF-1.4\n%lic", "application/pdf")},
        headers={"Authorization": f"Bearer {mgr_token}"},
    )
    assert up.status_code == 201
    doc_id = up.json()["id"]

    # BUYER cannot update profile, upload, download, delete, or submit
    assert (
        isolated_client.put(
            f"/api/v1/suppliers/businesses/{biz_id}/profile",
            json={"display_name": "Buyer Mutate"},
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/documents",
            data={"document_type": "gst_pan_kyc"},
            files={"file": ("b.pdf", b"%PDF-1.4\n%b", "application/pdf")},
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/documents/{doc_id}/download-url",
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.delete(
            f"/api/v1/suppliers/businesses/{biz_id}/documents/{doc_id}",
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/submit",
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )

    # Cross-tenant supplier outsider blocked on everything
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz_id}/profile",
            headers={"Authorization": f"Bearer {outsider_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.delete(
            f"/api/v1/suppliers/businesses/{biz_id}/documents/{doc_id}",
            headers={"Authorization": f"Bearer {outsider_token}"},
        ).status_code
        == 403
    )


def test_supplier_reject_edit_replace_kyc_resubmit_and_approve_lifecycle(
    isolated_client, db_session
):
    """Full Stage 4.1 lifecycle: submit -> admin reject -> edit/replace KYC -> resubmit -> approve."""
    admin_token = _create_admin_token(isolated_client, db_session, email="adm41@khushi.in")
    sup_token, _ = _register_and_login(
        isolated_client, email="life41@khushi.in", role="supplier"
    )
    biz_id = _create_supplier_business(isolated_client, sup_token, "Life 41 Jewels")
    profile = _save_complete_supplier_profile(isolated_client, sup_token, biz_id, "Life 41")
    profile_id = profile["id"]

    up1 = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/documents",
        data={"document_type": "trade_license"},
        files={"file": ("old.pdf", b"%PDF-1.4\n%old", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert up1.status_code == 201
    old_doc_id = up1.json()["id"]

    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )

    # Admin rejection without valid reason fails 422; with valid reason transitions to rejected
    assert (
        isolated_client.post(
            f"/api/v1/admin/suppliers/{profile_id}/review",
            json={"decision": "rejected", "status_reason": "No"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 422
    )
    rej = isolated_client.post(
        f"/api/v1/admin/suppliers/{profile_id}/review",
        json={
            "decision": "rejected",
            "status_reason": "Please replace illegible trade license scan.",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert rej.status_code == 200
    assert rej.json()["supplier"]["verification_status"] == "rejected"

    # Non-admin cannot review
    assert (
        isolated_client.post(
            f"/api/v1/admin/suppliers/{profile_id}/review",
            json={"decision": "approved"},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 403
    )

    # Supplier edits profile, deletes old KYC, uploads replacement, and resubmits
    _save_complete_supplier_profile(isolated_client, sup_token, biz_id, "Life 41 Verified")
    assert (
        isolated_client.delete(
            f"/api/v1/suppliers/businesses/{biz_id}/documents/{old_doc_id}",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    up2 = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/documents",
        data={"document_type": "trade_license"},
        files={"file": ("clear.pdf", b"%PDF-1.4\n%clear", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert up2.status_code == 201

    resub = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/submit",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert resub.status_code == 200
    assert resub.json()["verification_status"] == "pending"
    assert resub.json()["status_reason"] is None

    # Admin inspects signed KYC URL and approves
    dl = isolated_client.get(
        f"/api/v1/suppliers/documents/{up2.json()['id']}/download-url",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert dl.status_code == 200
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in dl.json()["download_url"]

    appr = isolated_client.post(
        f"/api/v1/admin/suppliers/{profile_id}/review",
        json={"decision": "approved"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert appr.status_code == 200
    assert appr.json()["supplier"]["verification_status"] == "approved"
