"""Backend automated tests for supplier verification, KYC documents, and privilege restrictions."""

from app.core.security import hash_password
from app.models.user import PlatformRole, User, UserStatus


def _register_and_login(
    client, email: str, role: str = "supplier", full_name: str = "Supplier User"
) -> str:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "SupplierPass1",
            "full_name": full_name,
            "role": role,
        },
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "SupplierPass1"},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def _create_admin_and_login(
    client, db_session, email: str = "supadmin@khushi.in"
) -> str:
    admin = User(
        email=email,
        password_hash=hash_password("AdminSupPass1"),
        full_name="KHUSHI Admin",
        role=PlatformRole.ADMIN,
        status=UserStatus.ACTIVE,
        is_email_verified=True,
    )
    db_session.add(admin)
    db_session.commit()

    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "AdminSupPass1"},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def _create_supplier_business(client, token: str, legal_name: str = "Surat Diamantaires LLP") -> str:
    res = client.post(
        "/api/v1/businesses",
        json={
            "account_type": "supplier",
            "legal_name": legal_name,
            "country": "IN",
            "default_currency": "INR",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 201
    return res.json()["id"]


def test_supplier_profile_creation_update_and_role_restrictions(isolated_client):
    cust_token = _register_and_login(isolated_client, "buyer_biz@khushi.in", role="customer")
    sup_owner = _register_and_login(isolated_client, "owner@suratgems.in", role="supplier")
    sup_buyer = _register_and_login(isolated_client, "viewer@suratgems.in", role="supplier")
    outsider = _register_and_login(isolated_client, "other@competitor.in", role="supplier")

    # Non-supplier B2B buyer business cannot use supplier verification endpoints
    buyer_biz = isolated_client.post(
        "/api/v1/businesses",
        json={"account_type": "b2b_buyer", "legal_name": "Retail Jewels Pvt Ltd"},
        headers={"Authorization": f"Bearer {cust_token}"},
    ).json()["id"]

    blocked_buyer_biz = isolated_client.put(
        f"/api/v1/suppliers/businesses/{buyer_biz}/profile",
        json={"display_name": "Should Fail"},
        headers={"Authorization": f"Bearer {cust_token}"},
    )
    assert blocked_buyer_biz.status_code == 403

    # Supplier owner creates supplier business and adds a Buyer member
    sup_biz_id = _create_supplier_business(isolated_client, sup_owner)
    assert (
        isolated_client.post(
            f"/api/v1/businesses/{sup_biz_id}/members",
            json={"email": "viewer@suratgems.in", "member_role": "buyer"},
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 201
    )

    # Buyer member & outsider cannot create/edit supplier profile
    assert (
        isolated_client.put(
            f"/api/v1/suppliers/businesses/{sup_biz_id}/profile",
            json={"display_name": "Buyer Attempt"},
            headers={"Authorization": f"Bearer {sup_buyer}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.put(
            f"/api/v1/suppliers/businesses/{sup_biz_id}/profile",
            json={"display_name": "Outsider Attempt"},
            headers={"Authorization": f"Bearer {outsider}"},
        ).status_code
        == 403
    )

    # Supplier owner creates & updates supplier profile with credentials
    create_prof = isolated_client.put(
        f"/api/v1/suppliers/businesses/{sup_biz_id}/profile",
        json={
            "display_name": "Surat Diamantaires",
            "years_in_business": 18,
            "specialties": "Natural & CVD Solitaires",
            "origin_hub": "Surat / Mumbai BDB",
            "trade_membership_body": "GJEPC",
            "trade_membership_number": "GJEPC-9921",
            "registration_number": "AAFS1234",
            "tax_id": "24AAFS1234E1Z2",
            "contact_email": "kyc@suratgems.in",
            "contact_phone": "+91 261 220 0000",
            "city": "Surat",
        },
        headers={"Authorization": f"Bearer {sup_owner}"},
    )
    assert create_prof.status_code == 200
    body = create_prof.json()
    assert body["verification_status"] == "pending"
    assert body["display_name"] == "Surat Diamantaires"
    assert body["tax_id"] == "24AAFS1234E1Z2"

    # Active member (buyer) can read supplier profile, outsider cannot
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{sup_biz_id}/profile",
            headers={"Authorization": f"Bearer {sup_buyer}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{sup_biz_id}/profile",
            headers={"Authorization": f"Bearer {outsider}"},
        ).status_code
        == 403
    )


def test_supplier_kyc_upload_validation_and_cross_tenant_access(isolated_client, db_session):
    sup_owner = _register_and_login(isolated_client, "kyc_owner@gems.in")
    other_supplier = _register_and_login(isolated_client, "kyc_other@gems.in")
    admin_token = _create_admin_and_login(isolated_client, db_session)

    biz_id = _create_supplier_business(isolated_client, sup_owner, "Bespoke Cutters LLP")

    # Cannot upload KYC document before creating supplier profile
    no_prof = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/documents",
        data={"document_type": "trade_license"},
        files={"file": ("license.pdf", b"%PDF-1.4\n%valid", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_owner}"},
    )
    assert no_prof.status_code == 400

    # Create profile
    assert (
        isolated_client.put(
            f"/api/v1/suppliers/businesses/{biz_id}/profile",
            json={"display_name": "Bespoke Cutters"},
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 200
    )

    # Reject invalid magic bytes
    bad_file = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/documents",
        data={"document_type": "trade_license"},
        files={"file": ("license.pdf", b"not-a-pdf-payload", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_owner}"},
    )
    assert bad_file.status_code == 400

    # Upload valid PDF
    good_file = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/documents",
        data={"document_type": "trade_license"},
        files={"file": ("../../trade_license.pdf", b"%PDF-1.4\n%trade-doc", "application/pdf")},
        headers={"Authorization": f"Bearer {sup_owner}"},
    )
    assert good_file.status_code == 201
    doc_data = good_file.json()
    assert doc_data["original_filename"] == "trade_license.pdf"
    assert "storage_key" not in doc_data
    doc_id = doc_data["id"]

    # Another supplier cannot download this private KYC doc
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/documents/{doc_id}/download-url",
            headers={"Authorization": f"Bearer {other_supplier}"},
        ).status_code
        == 403
    )

    # Supplier owner and Admin can generate presigned download URLs
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/documents/{doc_id}/download-url",
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/documents/{doc_id}/download-url",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )


def test_supplier_verification_workflow_and_diamond_privilege_restrictions(
    isolated_client, db_session
):
    sup_owner = _register_and_login(isolated_client, "verify_owner@house.in")
    sup_mgr = _register_and_login(isolated_client, "verify_mgr@house.in")
    admin_token = _create_admin_and_login(isolated_client, db_session)

    biz_id = _create_supplier_business(isolated_client, sup_owner, "Heritage Diamond House")
    assert (
        isolated_client.post(
            f"/api/v1/businesses/{biz_id}/members",
            json={"email": "verify_mgr@house.in", "member_role": "manager"},
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 201
    )

    # Unverified supplier without profile is blocked from creating/listing diamonds
    sample_diamond = {
        "sku": "KH-TEST-001",
        "title": "1.02ct D VVS1 Round Brilliant",
        "origin_type": "natural",
        "shape": "round",
        "carat": "1.020",
        "color": "D",
        "clarity": "VVS1",
        "cut": "excellent",
        "polish": "excellent",
        "symmetry": "excellent",
        "fluorescence": "none",
        "currency": "INR",
        "price_per_carat": "450000.0000",
    }
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
            json=sample_diamond,
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 403
    )

    # Create profile with missing credentials -> submission fails
    isolated_client.put(
        f"/api/v1/suppliers/businesses/{biz_id}/profile",
        json={"display_name": "Heritage House"},
        headers={"Authorization": f"Bearer {sup_owner}"},
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/submit",
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 400
    )

    # Complete credentials, still fails without KYC doc
    isolated_client.put(
        f"/api/v1/suppliers/businesses/{biz_id}/profile",
        json={
            "display_name": "Heritage House",
            "registration_number": "LLP-98765",
            "tax_id": "27AABCH9876D1Z1",
            "contact_email": "compliance@heritage.in",
            "contact_phone": "+91 22 4455 6677",
            "city": "Mumbai",
        },
        headers={"Authorization": f"Bearer {sup_mgr}"},
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/submit",
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 400
    )

    # Upload KYC doc, verify Manager cannot submit (Owner only)
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/documents",
            data={"document_type": "gst_pan_kyc"},
            files={"file": ("gst.pdf", b"%PDF-1.4\n%gst", "application/pdf")},
            headers={"Authorization": f"Bearer {sup_mgr}"},
        ).status_code
        == 201
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/submit",
            headers={"Authorization": f"Bearer {sup_mgr}"},
        ).status_code
        == 403
    )

    # Owner submits -> pending
    sub_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/submit",
        headers={"Authorization": f"Bearer {sup_owner}"},
    )
    assert sub_res.status_code == 200
    profile_id = sub_res.json()["id"]

    # Non-admin blocked from admin supplier routes
    assert (
        isolated_client.get(
            "/api/v1/admin/suppliers",
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 403
    )

    # Admin lists pending suppliers
    admin_list = isolated_client.get(
        "/api/v1/admin/suppliers?verification_status=pending",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_list.status_code == 200
    sup_payload = admin_list.json()
    assert sup_payload["total"] == 1
    assert sup_payload["page"] == 1
    assert sup_payload["total_pages"] == 1
    assert len(sup_payload["items"]) == 1

    # Reject without reason -> 422
    assert (
        isolated_client.post(
            f"/api/v1/admin/suppliers/{profile_id}/review",
            json={"decision": "rejected"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 422
    )

    # Admin rejects with reason -> still blocked from diamond ops
    rej = isolated_client.post(
        f"/api/v1/admin/suppliers/{profile_id}/review",
        json={
            "decision": "rejected",
            "status_reason": "Please attach gem association membership certificate.",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert rej.status_code == 200
    assert rej.json()["supplier"]["verification_status"] == "rejected"
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
            json=sample_diamond,
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 403
    )

    # Supplier uploads membership doc, resubmits, admin approves
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/documents",
            data={"document_type": "gem_association_membership"},
            files={"file": ("gjepc.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 16, "image/png")},
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 201
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/submit",
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 200
    )
    appr = isolated_client.post(
        f"/api/v1/admin/suppliers/{profile_id}/review",
        json={"decision": "approved"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert appr.status_code == 200
    assert appr.json()["supplier"]["verification_status"] == "approved"
    assert all(d["review_status"] == "approved" for d in appr.json()["documents"])

    # Approved supplier can now create diamond draft
    created = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json=sample_diamond,
        headers={"Authorization": f"Bearer {sup_owner}"},
    )
    assert created.status_code == 201

    # Admin suspends supplier -> supplier immediately loses diamond and profile edit access
    susp = isolated_client.post(
        f"/api/v1/admin/suppliers/{profile_id}/review",
        json={
            "decision": "suspended",
            "status_reason": "Compliance audit hold on supplier account.",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert susp.status_code == 200
    assert susp.json()["supplier"]["verification_status"] == "suspended"

    assert (
        isolated_client.put(
            f"/api/v1/suppliers/businesses/{biz_id}/profile",
            json={"display_name": "Modified While Suspended"},
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
            json={**sample_diamond, "sku": "KH-TEST-002"},
            headers={"Authorization": f"Bearer {sup_owner}"},
        ).status_code
        == 403
    )

    # Audit history captures the full verification lifecycle
    actions = [e["action"] for e in susp.json()["audit_history"]]
    for expected in (
        "supplier_verification_suspended",
        "supplier_verification_approved",
        "supplier_verification_rejected",
        "supplier_verification_submitted",
        "supplier_kyc_uploaded",
        "supplier_profile_created",
    ):
        assert expected in actions
