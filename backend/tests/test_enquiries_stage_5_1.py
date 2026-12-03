"""Stage 5.1: Enquiries & Quotes backend API, concurrency, DB constraint, and privacy tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json
import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
    BusinessType,
    MembershipStatus,
    OnboardingStatus,
)
from app.models.diamond import Diamond, DiamondListingStatus
from app.models.enquiry import DiamondQuotation, EnquiryStatus, QuotationStatus
from app.models.supplier import SupplierProfile, SupplierVerificationStatus
from app.models.user import PlatformRole, User, UserStatus
from tests.test_security_phase_d import (
    _create_admin_token,
    _register_and_login,
    _sample_diamond_payload,
    _setup_approved_supplier,
)


def _create_published_diamond(
    client,
    *,
    sup_token: str,
    biz_id: str,
    admin_token: str,
    sku: str,
    quantity_available: int = 2,
    carat: str = "1.500",
    price_per_carat: str = "400000.0000",
) -> str:
    payload = {
        **_sample_diamond_payload(sku),
        "title": f"{carat}ct D VVS1 {sku}",
        "carat": carat,
        "price_per_carat": price_per_carat,
        "quantity_available": quantity_available,
    }
    create_res = client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json=payload,
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert create_res.status_code == 201, create_res.text
    diamond_id = create_res.json()["id"]

    cert_res = client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
        json={
            "lab_name": "GIA",
            "certificate_number": f"GIA-{sku}",
            "issue_date": "2026-02-01",
            "verification_url": f"https://www.gia.edu/report-check?reportno={sku}",
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert cert_res.status_code == 201, cert_res.text

    sub_res = client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/submit",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert sub_res.status_code == 200, sub_res.text

    pub_res = client.post(
        f"/api/v1/admin/diamonds/{diamond_id}/moderate",
        json={"decision": "published"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert pub_res.status_code == 200, pub_res.text
    return diamond_id


def _create_b2b_buyer_org(
    db_session,
    *,
    owner_user_id: uuid.UUID,
    legal_name: str,
    onboarding_status: OnboardingStatus = OnboardingStatus.APPROVED,
    is_active: bool = True,
    extra_buyer_user_id: uuid.UUID | None = None,
) -> BusinessAccount:
    biz = BusinessAccount(
        account_type=BusinessType.B2B_BUYER,
        legal_name=legal_name,
        trade_name=legal_name,
        country="IN",
        default_currency="INR",
        contact_email="private-b2b@example.in",
        contact_phone="+919999988888",
        tax_id="27B2BTEST1234Z1",
        onboarding_status=onboarding_status,
        is_active=is_active,
    )
    db_session.add(biz)
    db_session.flush()

    db_session.add(
        BusinessMembership(
            business_account_id=biz.id,
            user_id=owner_user_id,
            member_role=BusinessMembershipRole.OWNER,
            status=MembershipStatus.ACTIVE,
            added_by_user_id=owner_user_id,
        )
    )
    if extra_buyer_user_id is not None:
        db_session.add(
            BusinessMembership(
                business_account_id=biz.id,
                user_id=extra_buyer_user_id,
                member_role=BusinessMembershipRole.BUYER,
                status=MembershipStatus.ACTIVE,
                added_by_user_id=owner_user_id,
            )
        )
    db_session.commit()
    return biz


def test_enquiry_creation_b2b_authorization_and_partial_unique_indexes(
    isolated_client, db_session
):
    """Enforces personal/B2B identities via partial unique indexes, role blocks, and diamond eligibility."""
    admin_token = _create_admin_token(isolated_client, db_session, email="enq_adm@khushi.in")
    sup_token, sup_biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="enq_sup@khushi.in",
        legal_name="Enq Supplier House Pvt Ltd",
        display_name="Enq Supplier Atelier",
        admin_token=admin_token,
    )
    diamond_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=sup_biz_id,
        admin_token=admin_token,
        sku="ENQ-51-A",
        quantity_available=2,
    )

    draft_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{sup_biz_id}/diamonds",
        json={**_sample_diamond_payload("ENQ-DRAFT-51"), "title": "Draft Stone"},
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]

    cust1_token, cust1_user = _register_and_login(
        isolated_client, email="collector1@khushi.in", full_name="Aarav Collector", role="customer"
    )
    cust2_token, cust2_user = _register_and_login(
        isolated_client, email="b2b_buyer1@khushi.in", full_name="Neha Buyer", role="customer"
    )
    outsider_token, _ = _register_and_login(
        isolated_client, email="outsider@khushi.in", full_name="Outsider", role="customer"
    )

    approved_b2b = _create_b2b_buyer_org(
        db_session,
        owner_user_id=uuid.UUID(cust1_user["id"]),
        extra_buyer_user_id=uuid.UUID(cust2_user["id"]),
        legal_name="Navratna Fine Jewels",
        onboarding_status=OnboardingStatus.APPROVED,
    )
    draft_b2b = _create_b2b_buyer_org(
        db_session,
        owner_user_id=uuid.UUID(cust1_user["id"]),
        legal_name="Unverified Buyer Draft Co",
        onboarding_status=OnboardingStatus.DRAFT,
    )

    base_payload = {
        "diamond_id": diamond_id,
        "enquiry_type": "price_quote",
        "requested_quantity": 2,
        "subject": "Trade quotation request",
        "buyer_notes": "Requesting your best trade pricing for 2 units.",
        "target_price_per_carat": "380000.0000",
    }

    # Suppliers and admins cannot open buyer enquiries (403)
    for forbidden_token in (sup_token, admin_token):
        assert (
            isolated_client.post(
                "/api/v1/enquiries",
                json=base_payload,
                headers={"Authorization": f"Bearer {forbidden_token}"},
            ).status_code
            == 403
        )

    # Unapproved B2B buyer business & supplier business & non-member blocked (403)
    assert (
        isolated_client.post(
            "/api/v1/enquiries",
            json={**base_payload, "buyer_business_id": str(draft_b2b.id)},
            headers={"Authorization": f"Bearer {cust1_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.post(
            "/api/v1/enquiries",
            json={**base_payload, "buyer_business_id": sup_biz_id},
            headers={"Authorization": f"Bearer {cust1_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.post(
            "/api/v1/enquiries",
            json={**base_payload, "buyer_business_id": str(approved_b2b.id)},
            headers={"Authorization": f"Bearer {outsider_token}"},
        ).status_code
        == 403
    )

    # Unpublished diamond & excess quantity blocked
    assert (
        isolated_client.post(
            "/api/v1/enquiries",
            json={**base_payload, "diamond_id": draft_id, "requested_quantity": 1},
            headers={"Authorization": f"Bearer {cust1_token}"},
        ).status_code
        == 404
    )
    assert (
        isolated_client.post(
            "/api/v1/enquiries",
            json={**base_payload, "requested_quantity": 3},
            headers={"Authorization": f"Bearer {cust1_token}"},
        ).status_code
        == 409
    )

    # Personal collector enquiry succeeds (buyer_business_id=None)
    p_res = isolated_client.post(
        "/api/v1/enquiries",
        json=base_payload,
        headers={"Authorization": f"Bearer {cust1_token}"},
    )
    assert p_res.status_code == 201, p_res.text
    personal_enq_id = p_res.json()["enquiry"]["id"]
    assert p_res.json()["enquiry"]["buyer_kind"] == "collector"

    # Duplicate active personal enquiry blocked by partial unique index (409)
    dup_personal = isolated_client.post(
        "/api/v1/enquiries",
        json=base_payload,
        headers={"Authorization": f"Bearer {cust1_token}"},
    )
    assert dup_personal.status_code == 409

    # Same user CAN separately open an enquiry on behalf of approved B2B org (distinct buyer identity)
    b2b_res = isolated_client.post(
        "/api/v1/enquiries",
        json={**base_payload, "buyer_business_id": str(approved_b2b.id)},
        headers={"Authorization": f"Bearer {cust1_token}"},
    )
    assert b2b_res.status_code == 201, b2b_res.text
    b2b_enq_id = b2b_res.json()["enquiry"]["id"]
    assert b2b_res.json()["enquiry"]["buyer_kind"] == "b2b_buyer"

    # Second buyer (BUYER role) in the SAME B2B org cannot open duplicate org enquiry (409),
    # yet CAN view the existing org enquiry, while NOT seeing cust1's personal enquiry
    dup_b2b = isolated_client.post(
        "/api/v1/enquiries",
        json={**base_payload, "buyer_business_id": str(approved_b2b.id)},
        headers={"Authorization": f"Bearer {cust2_token}"},
    )
    assert dup_b2b.status_code == 409
    assert (
        isolated_client.get(
            f"/api/v1/enquiries/{b2b_enq_id}",
            headers={"Authorization": f"Bearer {cust2_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.get(
            f"/api/v1/enquiries/{personal_enq_id}",
            headers={"Authorization": f"Bearer {cust2_token}"},
        ).status_code
        == 403
    )

    # Suspending cust2's B2B membership revokes access dynamically
    mem = db_session.query(BusinessMembership).filter_by(
        business_account_id=approved_b2b.id,
        user_id=uuid.UUID(cust2_user["id"]),
    ).one()
    mem.status = MembershipStatus.SUSPENDED
    db_session.commit()
    assert (
        isolated_client.get(
            f"/api/v1/enquiries/{b2b_enq_id}",
            headers={"Authorization": f"Bearer {cust2_token}"},
        ).status_code
        == 403
    )

    # Closing personal enquiry allows the collector to open a fresh enquiry for the same diamond
    close_res = isolated_client.post(
        f"/api/v1/enquiries/{personal_enq_id}/close",
        json={"reason": "Withdrawing initial enquiry before updating terms."},
        headers={"Authorization": f"Bearer {cust1_token}"},
    )
    assert close_res.status_code == 200
    assert close_res.json()["enquiry"]["status"] == "closed"

    re_enq = isolated_client.post(
        "/api/v1/enquiries",
        json=base_payload,
        headers={"Authorization": f"Bearer {cust1_token}"},
    )
    assert re_enq.status_code == 201


def test_quotation_issuance_revision_quantity_check_expiry_and_no_stock_mutation(
    isolated_client, db_session
):
    """Validates stock sufficiency during quote issuance & revision, Decimal math, versioning, and expiry."""
    admin_token = _create_admin_token(isolated_client, db_session, email="qt_adm@khushi.in")
    sup1_token, biz1_id, sup1_prof_id = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="qt_sup1@khushi.in",
        legal_name="Qt1 Diamonds",
        display_name="Qt1 Atelier",
        admin_token=admin_token,
    )
    sup2_token, biz2_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="qt_sup2@khushi.in",
        legal_name="Qt2 Diamonds",
        display_name="Qt2 Atelier",
        admin_token=admin_token,
    )
    # Add a BUYER member inside sup1 business (must stay read-only on quotations)
    sup_buyer_token, sup_buyer_user = _register_and_login(
        isolated_client, email="qt_sup_buyer@khushi.in", role="supplier"
    )
    db_session.add(
        BusinessMembership(
            business_account_id=uuid.UUID(biz1_id),
            user_id=uuid.UUID(sup_buyer_user["id"]),
            member_role=BusinessMembershipRole.BUYER,
            status=MembershipStatus.ACTIVE,
        )
    )
    db_session.commit()

    diamond_id = _create_published_diamond(
        isolated_client,
        sup_token=sup1_token,
        biz_id=biz1_id,
        admin_token=admin_token,
        sku="QT-51-A",
        quantity_available=2,
        carat="1.250",
        price_per_carat="400000.0000",
    )

    cust_token, _ = _register_and_login(
        isolated_client, email="qt_cust@khushi.in", full_name="Priya Shah", role="customer"
    )
    enq_res = isolated_client.post(
        "/api/v1/enquiries",
        json={
            "diamond_id": diamond_id,
            "enquiry_type": "bulk_parcel",
            "requested_quantity": 2,
            "subject": "Request 2 matched units",
            "buyer_notes": "Need trade pricing for 2 units.",
        },
        headers={"Authorization": f"Bearer {cust_token}"},
    )
    assert enq_res.status_code == 201
    enq_id = enq_res.json()["enquiry"]["id"]

    future_iso = (datetime.now(UTC) + timedelta(days=5)).isoformat()
    quote_payload = {
        "quoted_price_per_carat": "390000.5555",
        "currency": "INR",
        "valid_until": future_iso,
        "payment_terms": "Advance RTGS",
        "delivery_timeline": "4 business days",
        "supplier_notes": "Valid for 5 days.",
    }

    # Cross-supplier access blocked (404) & supplier BUYER blocked from quoting (403)
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz2_id}/enquiries/{enq_id}",
            headers={"Authorization": f"Bearer {sup2_token}"},
        ).status_code
        == 404
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{enq_id}/quotations",
            json=quote_payload,
            headers={"Authorization": f"Bearer {sup_buyer_token}"},
        ).status_code
        == 403
    )

    # Naive datetime & wrong currency rejected (422)
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{enq_id}/quotations",
            json={**quote_payload, "valid_until": "2030-01-01T12:00:00"},
            headers={"Authorization": f"Bearer {sup1_token}"},
        ).status_code
        == 422
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{enq_id}/quotations",
            json={**quote_payload, "currency": "USD"},
            headers={"Authorization": f"Bearer {sup1_token}"},
        ).status_code
        == 422
    )

    # MANDATORY CHECK 1: Initial quotation issuance blocked (409) when stock < requested_quantity
    diamond_obj = db_session.get(Diamond, uuid.UUID(diamond_id))
    diamond_obj.quantity_available = 1
    db_session.commit()

    insuff_init = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{enq_id}/quotations",
        json=quote_payload,
        headers={"Authorization": f"Bearer {sup1_token}"},
    )
    assert insuff_init.status_code == 409

    # Restore stock to 2 -> v1 quotation succeeds with exact Decimal ROUND_HALF_UP total
    diamond_obj.quantity_available = 2
    db_session.commit()

    q1_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{enq_id}/quotations",
        json=quote_payload,
        headers={"Authorization": f"Bearer {sup1_token}"},
    )
    assert q1_res.status_code == 201, q1_res.text
    q1_data = q1_res.json()
    assert q1_data["enquiry"]["status"] == "quoted"
    assert q1_data["enquiry"]["active_quotation"]["version"] == 1
    # 1.250 * 390000.5555 * 2 = 975001.38875 -> 975001.39
    assert q1_data["enquiry"]["active_quotation"]["quoted_total_price"] == "975001.39"

    # Partial unique index check at DB level: cannot insert a second ACTIVE quote on same enquiry
    with pytest.raises(IntegrityError):
        db_session.add(
            DiamondQuotation(
                enquiry_id=uuid.UUID(enq_id),
                version=99,
                currency="INR",
                quoted_price_per_carat=Decimal("350000.0000"),
                quoted_total_price=Decimal("875000.00"),
                valid_until=datetime.now(UTC) + timedelta(days=2),
                status=QuotationStatus.ACTIVE,
            )
        )
        db_session.commit()
    db_session.rollback()

    # MANDATORY CHECK 2: Quotation revision blocked (409) when stock < requested_quantity
    diamond_obj = db_session.get(Diamond, uuid.UUID(diamond_id))
    diamond_obj.quantity_available = 1
    db_session.commit()

    insuff_rev = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{enq_id}/quotations",
        json={**quote_payload, "quoted_price_per_carat": "380000.0000"},
        headers={"Authorization": f"Bearer {sup1_token}"},
    )
    assert insuff_rev.status_code == 409

    # Restore stock to 2 -> revise to v2 supersedes v1 without altering v1 historical terms
    diamond_obj.quantity_available = 2
    db_session.commit()

    q2_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{enq_id}/quotations",
        json={
            **quote_payload,
            "quoted_price_per_carat": "380000.0000",
            "supplier_notes": "Revised lower trade offer v2.",
        },
        headers={"Authorization": f"Bearer {sup1_token}"},
    )
    assert q2_res.status_code == 201
    quotes = q2_res.json()["quotations"]
    assert len(quotes) == 2
    assert quotes[0]["version"] == 2 and quotes[0]["status"] == "active"
    assert quotes[1]["version"] == 1 and quotes[1]["status"] == "superseded"
    assert quotes[1]["quoted_price_per_carat"] == "390000.5555"

    # Simulate expiry on v2 -> respond fails 409 AND persists expired state cleanly
    v2_row = db_session.get(DiamondQuotation, uuid.UUID(quotes[0]["id"]))
    v2_row.valid_until = datetime.now(UTC) - timedelta(minutes=5)
    db_session.commit()

    exp_resp = isolated_client.post(
        f"/api/v1/enquiries/{enq_id}/respond",
        json={"decision": "accepted"},
        headers={"Authorization": f"Bearer {cust_token}"},
    )
    assert exp_resp.status_code == 409
    after_exp = isolated_client.get(
        f"/api/v1/enquiries/{enq_id}",
        headers={"Authorization": f"Bearer {cust_token}"},
    ).json()
    assert after_exp["enquiry"]["status"] == "expired"
    assert after_exp["quotations"][0]["status"] == "expired"

    # Supplier issues v3 from expired -> Buyer accepts v3 -> stock NOT decremented!
    q3_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{enq_id}/quotations",
        json={**quote_payload, "quoted_price_per_carat": "375000.0000"},
        headers={"Authorization": f"Bearer {sup1_token}"},
    )
    assert q3_res.status_code == 201
    assert q3_res.json()["enquiry"]["active_quotation"]["version"] == 3

    acc_res = isolated_client.post(
        f"/api/v1/enquiries/{enq_id}/respond",
        json={"decision": "accepted", "response_notes": "Accepted v3 terms."},
        headers={"Authorization": f"Bearer {cust_token}"},
    )
    assert acc_res.status_code == 200
    assert acc_res.json()["enquiry"]["status"] == "accepted"
    assert acc_res.json()["quotations"][0]["status"] == "accepted"

    # Inventory remains completely unchanged (non-reserving Stage 5.1 contract)
    db_session.expire_all()
    refreshed_diamond = db_session.get(Diamond, uuid.UUID(diamond_id))
    assert refreshed_diamond.quantity_available == 2
    assert refreshed_diamond.is_available is True

    # Terminal enquiry rejects further quoting or closing (409)
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{enq_id}/quotations",
            json=quote_payload,
            headers={"Authorization": f"Bearer {sup1_token}"},
        ).status_code
        == 409
    )
    assert (
        isolated_client.post(
            f"/api/v1/enquiries/{enq_id}/close",
            json={"reason": "Too late to close after acceptance."},
            headers={"Authorization": f"Bearer {cust_token}"},
        ).status_code
        == 409
    )

    # Admin oversight & PII redaction checks
    for non_admin in (cust_token, sup1_token):
        assert (
            isolated_client.get(
                "/api/v1/admin/enquiries",
                headers={"Authorization": f"Bearer {non_admin}"},
            ).status_code
            == 403
        )

    admin_detail = isolated_client.get(
        f"/api/v1/admin/enquiries/{enq_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert admin_detail.status_code == 200
    audit_actions = [a["action"] for a in admin_detail.json()["audit_history"]]
    for expected in (
        "enquiry_created",
        "enquiry_quoted",
        "enquiry_quotation_expired",
        "enquiry_quotation_accepted",
    ):
        assert expected in audit_actions

    raw_buyer_view = json.dumps(acc_res.json())
    assert "enq_sup@khushi.in" not in raw_buyer_view
    assert "qt_sup1@khushi.in" not in raw_buyer_view
    assert "+919820012345" not in raw_buyer_view

    raw_sup_view = json.dumps(q3_res.json())
    assert "qt_cust@khushi.in" not in raw_sup_view


def test_concurrent_duplicate_enquiry_and_concurrent_acceptance_locking(
    isolated_client, db_session
):
    """ThreadPoolExecutor verifies PostgreSQL partial unique indexes and row locks under concurrency."""
    admin_token = _create_admin_token(isolated_client, db_session, email="conc_adm@khushi.in")
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="conc_sup@khushi.in",
        legal_name="Conc Gems",
        display_name="Conc Gems",
        admin_token=admin_token,
    )
    diamond_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="CONC-51",
        quantity_available=1,
    )

    b1_token, b1_user = _register_and_login(
        isolated_client, email="conc_b1@khushi.in", role="customer"
    )
    b2_token, b2_user = _register_and_login(
        isolated_client, email="conc_b2@khushi.in", role="customer"
    )
    org = _create_b2b_buyer_org(
        db_session,
        owner_user_id=uuid.UUID(b1_user["id"]),
        extra_buyer_user_id=uuid.UUID(b2_user["id"]),
        legal_name="Concurrent B2B Jewels",
        onboarding_status=OnboardingStatus.APPROVED,
    )

    payload = {
        "diamond_id": diamond_id,
        "buyer_business_id": str(org.id),
        "enquiry_type": "price_quote",
        "requested_quantity": 1,
        "subject": "Concurrent B2B enquiry",
        "buyer_notes": "Testing concurrent duplicate creation guard.",
    }

    def fire_create(token: str):
        return isolated_client.post(
            "/api/v1/enquiries",
            json=payload,
            headers={"Authorization": f"Bearer {token}"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(fire_create, b1_token)
        f2 = pool.submit(fire_create, b2_token)
        r1, r2 = f1.result(), f2.result()

    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [201, 409]
    enq_id = (r1 if r1.status_code == 201 else r2).json()["enquiry"]["id"]

    # Issue quotation, then concurrently race accept vs accept
    q_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/enquiries/{enq_id}/quotations",
        json={
            "quoted_price_per_carat": "395000.0000",
            "currency": "INR",
            "valid_until": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert q_res.status_code == 201

    def fire_accept(token: str):
        return isolated_client.post(
            f"/api/v1/enquiries/{enq_id}/respond",
            json={"decision": "accepted"},
            headers={"Authorization": f"Bearer {token}"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        a1 = pool.submit(fire_accept, b1_token)
        a2 = pool.submit(fire_accept, b2_token)
        ar1, ar2 = a1.result(), a2.result()

    accept_statuses = sorted([ar1.status_code, ar2.status_code])
    assert accept_statuses == [200, 409]
