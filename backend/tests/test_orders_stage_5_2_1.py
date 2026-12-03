"""Stage 5.2.1 Orders, Supplier Sub-Orders, Reservations, Idempotency & Locking Tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import threading
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.models.audit import AuditLog
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
    BusinessType,
    MembershipStatus,
    OnboardingStatus,
)
from app.models.diamond import Diamond, DiamondListingStatus
from app.models.enquiry import (
    DiamondEnquiry,
    DiamondQuotation,
    EnquiryStatus,
    QuotationStatus,
)
from app.models.order import (
    InventoryReservation,
    Order,
    OrderItem,
    OrderPaymentStatus,
    OrderStatus,
    ReservationStatus,
    SupplierFulfilmentStatus,
    SupplierOrder,
)
from app.models.supplier import SupplierProfile, SupplierVerificationStatus
from app.services.order_service import expire_stale_order_reservations
from tests.conftest import TestSessionLocal
from tests.test_enquiries_stage_5_1 import (
    _create_b2b_buyer_org,
    _create_published_diamond,
)
from tests.test_security_phase_d import (
    _create_admin_token,
    _register_and_login,
    _sample_diamond_payload,
    _setup_approved_supplier,
)


def _shipping_payload(**overrides) -> dict:
    base = {
        "recipient_name": "Kavya Sharma",
        "phone": "+919820011223",
        "address_line1": "Suite 14, Opera House",
        "city": "Mumbai",
        "state": "Maharashtra",
        "postal_code": "400004",
        "country": "IN",
    }
    base.update(overrides)
    return base


def test_multi_supplier_catalogue_order_overridden_price_idempotency_and_b2b_auth(
    isolated_client, db_session
):
    """Multi-supplier order snapshots overridden prices cleanly, computes 2.5% commission, and enforces idempotency."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="ord_adm1@khushi.in"
    )
    sup1_token, biz1_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="ord_sup1@khushi.in",
        legal_name="Atelier Alpha LLP",
        display_name="Atelier Alpha",
        admin_token=admin_token,
    )
    sup2_token, biz2_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="ord_sup2@khushi.in",
        legal_name="Atelier Beta LLP",
        display_name="Atelier Beta",
        admin_token=admin_token,
    )

    # Diamond 1 with explicit custom overridden total_price != carat * price_per_carat
    d1_create = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz1_id}/diamonds",
        json={
            **_sample_diamond_payload("ORD-OVR-1"),
            "title": "2.00ct Custom Priced Solitaire",
            "carat": "2.000",
            "price_per_carat": "300000.0000",
            "total_price": "575000.00",  # explicitly overridden below 600,000.00
            "quantity_available": 3,
        },
        headers={"Authorization": f"Bearer {sup1_token}"},
    )
    assert d1_create.status_code == 201, d1_create.text
    d1_id = d1_create.json()["id"]
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz1_id}/diamonds/{d1_id}/certifications",
            json={"lab_name": "GIA", "certificate_number": "GIA-ORD-OVR-1"},
            headers={"Authorization": f"Bearer {sup1_token}"},
        ).status_code
        == 201
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz1_id}/diamonds/{d1_id}/submit",
            headers={"Authorization": f"Bearer {sup1_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{d1_id}/moderate",
            json={"decision": "published"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )

    # Diamond 2 from Supplier 2
    d2_id = _create_published_diamond(
        isolated_client,
        sup_token=sup2_token,
        biz_id=biz2_id,
        admin_token=admin_token,
        sku="ORD-SUP2-1",
        carat="1.250",
        price_per_carat="200000.0000",  # 250,000.00 per unit
        quantity_available=2,
    )

    buyer_token, buyer_user = _register_and_login(
        isolated_client,
        email="ord_b2b_buyer@khushi.in",
        full_name="Rohan Kapoor",
        role="customer",
    )
    other_token, _ = _register_and_login(
        isolated_client,
        email="ord_other_buyer@khushi.in",
        full_name="Other Buyer",
        role="customer",
    )
    b2b_org = _create_b2b_buyer_org(
        db_session,
        owner_user_id=uuid.UUID(buyer_user["id"]),
        legal_name="Kapoor Jewellers Pvt Ltd",
    )
    unapproved_org = _create_b2b_buyer_org(
        db_session,
        owner_user_id=uuid.UUID(buyer_user["id"]),
        legal_name="Draft Org",
        onboarding_status=OnboardingStatus.SUBMITTED,
    )

    # Supplier account cannot create buyer orders
    assert (
        isolated_client.post(
            "/api/v1/orders",
            json={
                "items": [{"source_type": "catalogue", "diamond_id": d1_id, "quantity": 1}],
                "shipping_address": _shipping_payload(),
            },
            headers={
                "Authorization": f"Bearer {sup1_token}",
                "Idempotency-Key": "sup-blocked-key-01",
            },
        ).status_code
        == 403
    )

    # Duplicate diamond lines in one order rejected explicitly (422)
    dup_line_res = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {"source_type": "catalogue", "diamond_id": d1_id, "quantity": 1},
                {"source_type": "catalogue", "diamond_id": d1_id, "quantity": 1},
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": "dup-diamond-lines-01",
        },
    )
    assert dup_line_res.status_code == 422

    # Unapproved B2B org rejected (403)
    assert (
        isolated_client.post(
            "/api/v1/orders",
            json={
                "buyer_business_id": str(unapproved_org.id),
                "items": [{"source_type": "catalogue", "diamond_id": d1_id, "quantity": 1}],
                "shipping_address": _shipping_payload(),
            },
            headers={
                "Authorization": f"Bearer {buyer_token}",
                "Idempotency-Key": "unapproved-org-key-01",
            },
        ).status_code
        == 403
    )

    # Valid multi-supplier B2B order: 2 units of D1 (2 * 575,000 = 1,150,000.00) + 1 unit of D2 (250,000.00)
    order_payload = {
        "buyer_business_id": str(b2b_org.id),
        "items": [
            {"source_type": "catalogue", "diamond_id": d1_id, "quantity": 2},
            {"source_type": "catalogue", "diamond_id": d2_id, "quantity": 1},
        ],
        "shipping_address": _shipping_payload(),
    }
    idem_key = "b2b-multi-supplier-order-001"
    create_res = isolated_client.post(
        "/api/v1/orders",
        json=order_payload,
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": idem_key,
        },
    )
    assert create_res.status_code == 201, create_res.text
    order_data = create_res.json()
    assert order_data["order_status"] == "pending_payment"
    assert order_data["payment_status"] == "unpaid"
    assert Decimal(order_data["subtotal_amount"]) == Decimal("1400000.00")
    assert Decimal(order_data["tax_amount"]) == Decimal("0.00")
    assert Decimal(order_data["total_amount"]) == Decimal("1400000.00")
    assert len(order_data["supplier_orders"]) == 2
    assert order_data["buyer_kind"] == "b2b_buyer"

    # Verify DB reserved quantities and exact 2.50% commission snapshot (28750.00 + 6250.00)
    db_session.expire_all()
    d1_db = db_session.get(Diamond, uuid.UUID(d1_id))
    d2_db = db_session.get(Diamond, uuid.UUID(d2_id))
    assert d1_db.quantity_reserved == 2 and d1_db.quantity_available == 3
    assert d2_db.quantity_reserved == 1 and d2_db.quantity_available == 2

    sub_rows = list(
        db_session.scalars(
            select(SupplierOrder).where(SupplierOrder.order_id == uuid.UUID(order_data["id"]))
        ).all()
    )
    gross_to_sub = {s.gross_amount: s for s in sub_rows}
    assert gross_to_sub[Decimal("1150000.00")].commission_rate == Decimal("0.0250")
    assert gross_to_sub[Decimal("1150000.00")].commission_amount == Decimal("28750.00")
    assert gross_to_sub[Decimal("1150000.00")].supplier_net_amount == Decimal("1121250.00")
    assert gross_to_sub[Decimal("250000.00")].commission_amount == Decimal("6250.00")
    assert gross_to_sub[Decimal("250000.00")].supplier_net_amount == Decimal("243750.00")

    # Idempotent replay (same key, identical payload) returns original order (200) and keeps reservations unchanged
    replay_res = isolated_client.post(
        "/api/v1/orders",
        json=order_payload,
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": idem_key,
        },
    )
    assert replay_res.status_code == 200
    assert replay_res.json()["id"] == order_data["id"]
    db_session.expire_all()
    assert db_session.get(Diamond, uuid.UUID(d1_id)).quantity_reserved == 2

    # Same key + different request payload returns 409 Conflict
    conflict_res = isolated_client.post(
        "/api/v1/orders",
        json={
            **order_payload,
            "shipping_address": _shipping_payload(city="Delhi"),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": idem_key,
        },
    )
    assert conflict_res.status_code == 409

    # Cross-buyer isolation on detail & list
    assert (
        isolated_client.get(
            f"/api/v1/orders/{order_data['id']}",
            headers={"Authorization": f"Bearer {other_token}"},
        ).status_code
        == 403
    )

    list_res = isolated_client.get(
        f"/api/v1/orders?buyer_business_id={b2b_org.id}",
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert list_res.status_code == 200
    assert list_res.json()["total"] == 1
    assert list_res.json()["items"][0]["id"] == order_data["id"]


def test_accepted_quotation_permanent_one_time_conversion_and_cancellation_lock(
    isolated_client, db_session
):
    """Accepted quotation uses authoritative quoted_total_price and can NEVER be converted twice even after cancel."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="qord_adm@khushi.in"
    )
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="qord_sup@khushi.in",
        legal_name="Quote Order Gems",
        display_name="Quote Order Gems",
        admin_token=admin_token,
    )
    diamond_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="QORD-01",
        carat="1.333",
        price_per_carat="300000.0000",
        quantity_available=5,
    )

    buyer_token, _ = _register_and_login(
        isolated_client,
        email="qord_buyer@khushi.in",
        full_name="Meera Desai",
        role="customer",
    )

    enq_res = isolated_client.post(
        "/api/v1/enquiries",
        json={
            "diamond_id": diamond_id,
            "enquiry_type": "bulk_parcel",
            "requested_quantity": 3,
            "subject": "Parcel quotation for 3 matching stones",
            "buyer_notes": "Please provide best B2C parcel pricing.",
        },
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert enq_res.status_code == 201
    enq_id = enq_res.json()["enquiry"]["id"]

    # Non-accepted quote cannot be converted
    quote_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/enquiries/{enq_id}/quotations",
        json={
            "quoted_price_per_carat": "250000.3333",
            "currency": "INR",
            "valid_until": (datetime.now(UTC) + timedelta(days=5)).isoformat(),
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert quote_res.status_code == 201
    quote_id = quote_res.json()["enquiry"]["active_quotation"]["id"]
    quoted_total = Decimal(
        quote_res.json()["enquiry"]["active_quotation"]["quoted_total_price"]
    )

    pre_accept = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [{"source_type": "quotation", "diamond_id": diamond_id, "quotation_id": quote_id}],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": "pre-accept-quote-01",
        },
    )
    assert pre_accept.status_code == 409

    # Accept quote -> stock still NOT reserved yet
    acc_res = isolated_client.post(
        f"/api/v1/enquiries/{enq_id}/respond",
        json={"decision": "accepted"},
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert acc_res.status_code == 200
    db_session.expire_all()
    assert db_session.get(Diamond, uuid.UUID(diamond_id)).quantity_reserved == 0

    # Mismatched quantity against accepted quote rejected (422)
    bad_qty = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {
                    "source_type": "quotation",
                    "diamond_id": diamond_id,
                    "quotation_id": quote_id,
                    "quantity": 2,
                }
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": "bad-quote-qty-01",
        },
    )
    assert bad_qty.status_code == 422

    # Valid conversion -> exact quoted_total_price preserved verbatim & quantity_reserved == 3
    conv_res = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {
                    "source_type": "quotation",
                    "diamond_id": diamond_id,
                    "quotation_id": quote_id,
                }
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": "convert-quote-order-01",
        },
    )
    assert conv_res.status_code == 201, conv_res.text
    order_id = conv_res.json()["id"]
    item_out = conv_res.json()["supplier_orders"][0]["items"][0]
    assert Decimal(item_out["line_total"]) == quoted_total
    assert Decimal(conv_res.json()["total_amount"]) == quoted_total
    assert item_out["quantity"] == 3

    db_session.expire_all()
    assert db_session.get(Diamond, uuid.UUID(diamond_id)).quantity_reserved == 3

    # Attempting to convert the same accepted quote again fails (409)
    second_conv = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {
                    "source_type": "quotation",
                    "diamond_id": diamond_id,
                    "quotation_id": quote_id,
                }
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": "convert-quote-order-02",
        },
    )
    assert second_conv.status_code == 409

    # Buyer cancels the unpaid order -> releases 3 reserved units cleanly
    cancel_res = isolated_client.post(
        f"/api/v1/orders/{order_id}/cancel",
        json={"reason": "Buyer decided to change parcel specs."},
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["order_status"] == "cancelled"
    assert cancel_res.json()["supplier_orders"][0]["fulfilment_status"] == "cancelled"
    assert (
        cancel_res.json()["supplier_orders"][0]["items"][0]["reservation_status"]
        == "released"
    )
    db_session.expire_all()
    assert db_session.get(Diamond, uuid.UUID(diamond_id)).quantity_reserved == 0

    # Double cancellation fails (409) without decrementing quantity_reserved below 0
    assert (
        isolated_client.post(
            f"/api/v1/orders/{order_id}/cancel",
            json={"reason": "Retry cancel should fail cleanly."},
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 409
    )

    # Mandatory safeguard #1: cancelled order MUST NOT make the same quotation reusable
    reuse_after_cancel = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {
                    "source_type": "quotation",
                    "diamond_id": diamond_id,
                    "quotation_id": quote_id,
                }
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": "convert-quote-after-cancel-03",
        },
    )
    assert reuse_after_cancel.status_code == 409


def test_concurrent_last_unit_crossed_locks_and_expiry_idempotency(
    isolated_client, db_session
):
    """Concurrent last-unit buys never oversell; crossed multi-diamond locks never deadlock; expiry releases once."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="conc_ord_adm@khushi.in"
    )
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="conc_ord_sup@khushi.in",
        legal_name="Concurrent Order House",
        display_name="Concurrent Order House",
        admin_token=admin_token,
    )
    d_last_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="LAST-UNIT-1",
        quantity_available=1,
    )
    d_pair_a = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="CROSS-A",
        quantity_available=2,
    )
    d_pair_b = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="CROSS-B",
        quantity_available=2,
    )

    b1_token, _ = _register_and_login(
        isolated_client, email="conc_b1@khushi.in", full_name="Buyer One", role="customer"
    )
    b2_token, _ = _register_and_login(
        isolated_client, email="conc_b2@khushi.in", full_name="Buyer Two", role="customer"
    )

    # 1. Race for last available unit
    def buy_last(tok: str, key: str):
        return isolated_client.post(
            "/api/v1/orders",
            json={
                "items": [{"source_type": "catalogue", "diamond_id": d_last_id, "quantity": 1}],
                "shipping_address": _shipping_payload(),
            },
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": key},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(buy_last, b1_token, "race-last-buyer-1")
        f2 = pool.submit(buy_last, b2_token, "race-last-buyer-2")
        r1, r2 = f1.result(), f2.result()

    assert sorted([r1.status_code, r2.status_code]) == [201, 409]
    winner = r1 if r1.status_code == 201 else r2
    winner_order_id = uuid.UUID(winner.json()["id"])

    db_session.expire_all()
    d_last = db_session.get(Diamond, uuid.UUID(d_last_id))
    assert d_last.quantity_available == 1
    assert d_last.quantity_reserved == 1

    # 2. Crossed multi-diamond orders ((A, B) vs (B, A)) serialize cleanly without deadlock
    def buy_crossed(tok: str, ids: list[str], key: str):
        return isolated_client.post(
            "/api/v1/orders",
            json={
                "items": [
                    {"source_type": "catalogue", "diamond_id": ids[0], "quantity": 1},
                    {"source_type": "catalogue", "diamond_id": ids[1], "quantity": 1},
                ],
                "shipping_address": _shipping_payload(),
            },
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": key},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(buy_crossed, b1_token, [d_pair_a, d_pair_b], "cross-order-ab-1")
        fb = pool.submit(buy_crossed, b2_token, [d_pair_b, d_pair_a], "cross-order-ba-2")
        ra, rb = fa.result(), fb.result()

    assert ra.status_code == 201 and rb.status_code == 201
    db_session.expire_all()
    assert db_session.get(Diamond, uuid.UUID(d_pair_a)).quantity_reserved == 2
    assert db_session.get(Diamond, uuid.UUID(d_pair_b)).quantity_reserved == 2

    # 3. Reservation expiry runs idempotently and releases stock cleanly once
    past = datetime.now(UTC) - timedelta(minutes=2)
    ord_row = db_session.get(Order, winner_order_id)
    ord_row.reservation_expires_at = past
    res_row = db_session.scalar(
        select(InventoryReservation).where(InventoryReservation.order_id == winner_order_id)
    )
    res_row.expires_at = past
    db_session.commit()

    # Concurrent expiry sweeps expire the order exactly once
    assert expire_stale_order_reservations(db_session) == 1
    assert expire_stale_order_reservations(db_session) == 0

    db_session.expire_all()
    ord_after = db_session.get(Order, winner_order_id)
    res_after = db_session.scalar(
        select(InventoryReservation).where(InventoryReservation.order_id == winner_order_id)
    )
    d_last_after = db_session.get(Diamond, uuid.UUID(d_last_id))
    assert ord_after.order_status == OrderStatus.CANCELLED
    assert ord_after.payment_status == OrderPaymentStatus.EXPIRED
    assert res_after.status == ReservationStatus.EXPIRED
    assert d_last_after.quantity_reserved == 0

    # Expired unit can now be reserved by Buyer Two cleanly
    new_buy = buy_last(b2_token, "buy-after-expiry-01")
    assert new_buy.status_code == 201

    # 4. DB-level CHECK prevents quantity_reserved > quantity_available directly
    with pytest.raises(IntegrityError):
        bad_diamond = db_session.get(Diamond, uuid.UUID(d_last_id))
        bad_diamond.quantity_reserved = 99
        db_session.commit()
    db_session.rollback()

    # 5. DB-level CHECK prevents negative quantity_available and negative quantity_reserved
    with pytest.raises(IntegrityError):
        neg_avail = db_session.get(Diamond, uuid.UUID(d_last_id))
        neg_avail.quantity_available = -1
        db_session.commit()
    db_session.rollback()

    with pytest.raises(IntegrityError):
        neg_res = db_session.get(Diamond, uuid.UUID(d_last_id))
        neg_res.quantity_reserved = -1
        db_session.commit()
    db_session.rollback()

    db_session.expire_all()
    restored_d = db_session.get(Diamond, uuid.UUID(d_last_id))
    assert restored_d.quantity_available >= 0
    assert restored_d.quantity_reserved >= 0


def test_concurrent_idempotency_replay_last_unit_catalogue_and_quotation(
    isolated_client, db_session
):
    """H1: Concurrent identical Idempotency-Key replays 200 OK for both last-unit catalogue and quotation orders."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="h1_adm@khushi.in"
    )
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="h1_sup@khushi.in",
        legal_name="Idempotency House",
        display_name="Idempotency House",
        admin_token=admin_token,
    )
    d_last_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="H1-LAST-1",
        quantity_available=1,
    )
    d_quote_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="H1-QUOTE-1",
        quantity_available=3,
    )
    buyer_token, _ = _register_and_login(
        isolated_client, email="h1_buyer@khushi.in", full_name="H1 Buyer", role="customer"
    )

    # 1. Concurrent identical Idempotency-Key on last-unit catalogue diamond
    barrier1 = threading.Barrier(2)
    cat_payload = {
        "items": [{"source_type": "catalogue", "diamond_id": d_last_id, "quantity": 1}],
        "shipping_address": _shipping_payload(),
    }

    def post_cat():
        barrier1.wait()
        return isolated_client.post(
            "/api/v1/orders",
            json=cat_payload,
            headers={
                "Authorization": f"Bearer {buyer_token}",
                "Idempotency-Key": "h1-conc-last-unit-01",
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1, f2 = pool.submit(post_cat), pool.submit(post_cat)
        r1, r2 = f1.result(), f2.result()

    assert sorted([r1.status_code, r2.status_code]) == [200, 201], (r1.text, r2.text)
    assert r1.json()["id"] == r2.json()["id"]
    db_session.expire_all()
    assert db_session.get(Diamond, uuid.UUID(d_last_id)).quantity_reserved == 1

    # Same key with different payload must still return 409 Conflict
    mismatch = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [{"source_type": "catalogue", "diamond_id": d_last_id, "quantity": 1}],
            "shipping_address": _shipping_payload(city="Jaipur"),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": "h1-conc-last-unit-01",
        },
    )
    assert mismatch.status_code == 409

    # 2. Concurrent identical Idempotency-Key on accepted quotation conversion
    enq = isolated_client.post(
        "/api/v1/enquiries",
        json={
            "diamond_id": d_quote_id,
            "enquiry_type": "price_quote",
            "requested_quantity": 2,
            "subject": "Concurrent quote idempotency",
            "buyer_notes": "Quote 2 units please.",
        },
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert enq.status_code == 201
    enq_id = enq.json()["enquiry"]["id"]

    quote = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/enquiries/{enq_id}/quotations",
        json={
            "quoted_price_per_carat": "350000.0000",
            "currency": "INR",
            "valid_until": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert quote.status_code == 201
    quote_id = quote.json()["enquiry"]["active_quotation"]["id"]

    assert (
        isolated_client.post(
            f"/api/v1/enquiries/{enq_id}/respond",
            json={"decision": "accepted"},
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 200
    )

    barrier2 = threading.Barrier(2)
    quote_payload = {
        "items": [
            {
                "source_type": "quotation",
                "diamond_id": d_quote_id,
                "quotation_id": quote_id,
            }
        ],
        "shipping_address": _shipping_payload(),
    }

    def post_quote():
        barrier2.wait()
        return isolated_client.post(
            "/api/v1/orders",
            json=quote_payload,
            headers={
                "Authorization": f"Bearer {buyer_token}",
                "Idempotency-Key": "h1-conc-quote-01",
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        fq1, fq2 = pool.submit(post_quote), pool.submit(post_quote)
        rq1, rq2 = fq1.result(), fq2.result()

    assert sorted([rq1.status_code, rq2.status_code]) == [200, 201], (rq1.text, rq2.text)
    assert rq1.json()["id"] == rq2.json()["id"]
    db_session.expire_all()
    assert db_session.get(Diamond, uuid.UUID(d_quote_id)).quantity_reserved == 2

    # Strict quotation quantity fingerprinting: None vs explicit mismatched quantity -> 409
    mismatch_quote = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {
                    "source_type": "quotation",
                    "diamond_id": d_quote_id,
                    "quotation_id": quote_id,
                    "quantity": 1,
                }
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": "h1-conc-quote-01",
        },
    )
    assert mismatch_quote.status_code == 409


def test_expired_order_lazy_reconciliation_and_concurrent_cancel_vs_expiry(
    isolated_client, db_session
):
    """M3 + Concurrent cancel vs expiry: reads reconcile expired holds, cancel after expiry fails cleanly as 409, stock released once."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="m3_adm@khushi.in"
    )
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="m3_sup@khushi.in",
        legal_name="M3 Diamonds",
        display_name="M3 Diamonds",
        admin_token=admin_token,
    )
    d1_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="M3-EXP-1",
        quantity_available=2,
    )
    d2_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="M3-EXP-2",
        quantity_available=2,
    )
    buyer_token, _ = _register_and_login(
        isolated_client, email="m3_buyer@khushi.in", full_name="M3 Buyer", role="customer"
    )

    # Order 1: expired order reconciled via GET /orders and GET /orders/{id}
    o1 = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [{"source_type": "catalogue", "diamond_id": d1_id, "quantity": 2}],
            "shipping_address": _shipping_payload(),
        },
        headers={"Authorization": f"Bearer {buyer_token}", "Idempotency-Key": "m3-order-get-01"},
    )
    assert o1.status_code == 201
    o1_id = uuid.UUID(o1.json()["id"])

    past = datetime.now(UTC) - timedelta(minutes=5)
    ord1 = db_session.get(Order, o1_id)
    ord1.reservation_expires_at = past
    db_session.commit()

    # Listing filtered by status=pending_payment reconciles and excludes expired order
    pending_list = isolated_client.get(
        "/api/v1/orders?status=pending_payment",
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert pending_list.status_code == 200
    assert pending_list.json()["total"] == 0

    # Detail GET returns reconciled cancelled + expired states and freed diamond stock
    detail = isolated_client.get(
        f"/api/v1/orders/{o1_id}",
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert detail.status_code == 200
    assert detail.json()["order_status"] == "cancelled"
    assert detail.json()["payment_status"] == "expired"
    assert detail.json()["supplier_orders"][0]["items"][0]["reservation_status"] == "expired"
    db_session.expire_all()
    assert db_session.get(Diamond, uuid.UUID(d1_id)).quantity_reserved == 0

    # Order 2: cancel after expiry rejects manual cancel (409) & classifies as expired (NOT unpaid/released)
    o2 = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [{"source_type": "catalogue", "diamond_id": d2_id, "quantity": 1}],
            "shipping_address": _shipping_payload(),
        },
        headers={"Authorization": f"Bearer {buyer_token}", "Idempotency-Key": "m3-order-exp-02"},
    )
    assert o2.status_code == 201
    o2_id = uuid.UUID(o2.json()["id"])

    ord2 = db_session.get(Order, o2_id)
    ord2.reservation_expires_at = past
    db_session.commit()

    cancel_expired = isolated_client.post(
        f"/api/v1/orders/{o2_id}/cancel",
        json={"reason": "Attempt cancel after expiry window."},
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert cancel_expired.status_code == 409
    with TestSessionLocal() as fresh_db:
        ord2_after = fresh_db.get(Order, o2_id)
        res2_rows = list(
            fresh_db.scalars(
                select(InventoryReservation).where(InventoryReservation.order_id == o2_id)
            ).all()
        )
        assert ord2_after.order_status == OrderStatus.CANCELLED
        assert ord2_after.payment_status == OrderPaymentStatus.EXPIRED
        assert len(res2_rows) == 1
        assert res2_rows[0].status == ReservationStatus.EXPIRED
        assert fresh_db.get(Diamond, uuid.UUID(d2_id)).quantity_reserved == 0

    # Order 2b: multi-item expired order releases every active reservation cleanly before 409
    o_multi = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {"source_type": "catalogue", "diamond_id": d1_id, "quantity": 1},
                {"source_type": "catalogue", "diamond_id": d2_id, "quantity": 1},
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": "m3-multi-exp-02b",
        },
    )
    assert o_multi.status_code == 201
    o_multi_id = uuid.UUID(o_multi.json()["id"])

    ord_multi = db_session.get(Order, o_multi_id)
    ord_multi.reservation_expires_at = past
    db_session.commit()

    cancel_multi_expired = isolated_client.post(
        f"/api/v1/orders/{o_multi_id}/cancel",
        json={"reason": "Attempt cancel after expiry window on multi-item order."},
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert cancel_multi_expired.status_code == 409
    with TestSessionLocal() as fresh_db:
        multi_after = fresh_db.get(Order, o_multi_id)
        multi_res = list(
            fresh_db.scalars(
                select(InventoryReservation).where(
                    InventoryReservation.order_id == o_multi_id
                )
            ).all()
        )
        assert multi_after.order_status == OrderStatus.CANCELLED
        assert multi_after.payment_status == OrderPaymentStatus.EXPIRED
        assert len(multi_res) == 2
        assert all(r.status == ReservationStatus.EXPIRED for r in multi_res)
        assert all(r.released_at is not None for r in multi_res)
        assert fresh_db.get(Diamond, uuid.UUID(d1_id)).quantity_reserved == 0
        assert fresh_db.get(Diamond, uuid.UUID(d2_id)).quantity_reserved == 0

    # Order 3: concurrent cancel vs expiry race releases stock exactly once
    o3 = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [{"source_type": "catalogue", "diamond_id": d2_id, "quantity": 2}],
            "shipping_address": _shipping_payload(),
        },
        headers={"Authorization": f"Bearer {buyer_token}", "Idempotency-Key": "m3-order-race-03"},
    )
    assert o3.status_code == 201
    o3_id = uuid.UUID(o3.json()["id"])
    ord3 = db_session.get(Order, o3_id)
    ord3.reservation_expires_at = past
    db_session.commit()

    race_barrier = threading.Barrier(2)

    def run_cancel():
        race_barrier.wait()
        return isolated_client.post(
            f"/api/v1/orders/{o3_id}/cancel",
            json={"reason": "Concurrent cancel vs sweep."},
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code

    def run_sweep():
        race_barrier.wait()
        with TestSessionLocal() as s:
            return expire_stale_order_reservations(s, order_ids=[o3_id])

    with ThreadPoolExecutor(max_workers=2) as pool:
        fc, fs = pool.submit(run_cancel), pool.submit(run_sweep)
        cancel_code, expired_cnt = fc.result(), fs.result()

    assert cancel_code == 409
    assert expired_cnt in (0, 1)
    db_session.expire_all()
    assert db_session.get(Diamond, uuid.UUID(d2_id)).quantity_reserved == 0
    assert db_session.get(Order, o3_id).payment_status == OrderPaymentStatus.EXPIRED
    audit_count = db_session.scalar(
        select(func.count(AuditLog.id)).where(
            AuditLog.entity_type == "order",
            AuditLog.entity_id == o3_id,
            AuditLog.action == "order_reservation_expired",
        )
    )
    assert audit_count == 1


def test_enquiry_expiry_atomicity_public_stock_privacy_and_validation_boundaries(
    isolated_client, db_session
):
    """Covers M1 enquiry atomicity, public reserved-stock visibility, mixed orders, cross-scope B2B quotes, eligibility & numeric 422."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="rem_adm@khushi.in"
    )
    sup1_token, biz1_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="rem_sup1@khushi.in",
        legal_name="Boundary Gems LLP",
        display_name="Boundary Gems",
        admin_token=admin_token,
    )
    sup2_token, biz2_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="rem_sup2@khushi.in",
        legal_name="Horizon Stones LLP",
        display_name="Horizon Stones",
        admin_token=admin_token,
    )

    d_pub_id = _create_published_diamond(
        isolated_client,
        sup_token=sup1_token,
        biz_id=biz1_id,
        admin_token=admin_token,
        sku="REM-PRIV-1",
        quantity_available=3,
        carat="2.000",
        price_per_carat="100000.0000",
    )
    d_q_id = _create_published_diamond(
        isolated_client,
        sup_token=sup1_token,
        biz_id=biz1_id,
        admin_token=admin_token,
        sku="REM-MIX-Q",
        quantity_available=4,
    )
    d_huge_id = _create_published_diamond(
        isolated_client,
        sup_token=sup2_token,
        biz_id=biz2_id,
        admin_token=admin_token,
        sku="REM-HUGE-1",
        quantity_available=10,
        carat="10.000",
        price_per_carat="5000000000.0000",  # 50,000,000,000.00 per unit
    )
    d_tiny_id = _create_published_diamond(
        isolated_client,
        sup_token=sup2_token,
        biz_id=biz2_id,
        admin_token=admin_token,
        sku="REM-TINY-1",
        quantity_available=500,
        carat="1.000",
        price_per_carat="1.0000",
    )

    buyer_token, buyer_user = _register_and_login(
        isolated_client, email="rem_buyer@khushi.in", full_name="Rem Buyer", role="customer"
    )
    colleague_token, colleague_user = _register_and_login(
        isolated_client,
        email="rem_colleague@khushi.in",
        full_name="Colleague",
        role="customer",
    )
    b2b_org = _create_b2b_buyer_org(
        db_session,
        owner_user_id=uuid.UUID(buyer_user["id"]),
        legal_name="Rem B2B Jewellers",
        extra_buyer_user_id=uuid.UUID(colleague_user["id"]),
    )

    # 1. Public catalogue/detail stock privacy when partially & fully reserved (Priority 5 #1)
    res_two = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [{"source_type": "catalogue", "diamond_id": d_pub_id, "quantity": 2}],
            "shipping_address": _shipping_payload(),
        },
        headers={"Authorization": f"Bearer {buyer_token}", "Idempotency-Key": "rem-hold-2-of-3"},
    )
    assert res_two.status_code == 201
    order_two_id = res_two.json()["id"]

    pub_detail = isolated_client.get(f"/api/v1/diamonds/{d_pub_id}")
    assert pub_detail.status_code == 200
    assert pub_detail.json()["quantity_available"] == 1
    assert pub_detail.json()["is_available"] is True
    assert "quantity_reserved" not in pub_detail.json()

    # Supplier endpoint preserves distinction between physical (3) and sellable (1)
    sup_detail = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz1_id}/diamonds/{d_pub_id}",
        headers={"Authorization": f"Bearer {sup1_token}"},
    )
    assert sup_detail.status_code == 200
    assert sup_detail.json()["quantity_available"] == 3
    assert sup_detail.json()["sellable_quantity"] == 1

    # Reserve final 1 unit -> fully reserved stone is hidden from public catalogue & returns 404 on detail
    res_last = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [{"source_type": "catalogue", "diamond_id": d_pub_id, "quantity": 1}],
            "shipping_address": _shipping_payload(),
        },
        headers={"Authorization": f"Bearer {colleague_token}", "Idempotency-Key": "rem-hold-last-1"},
    )
    assert res_last.status_code == 201

    assert isolated_client.get(f"/api/v1/diamonds/{d_pub_id}").status_code == 404
    cat_list = isolated_client.get("/api/v1/diamonds?q=REM-PRIV-1")
    assert cat_list.status_code == 200
    assert cat_list.json()["total"] == 0

    # Cancel first order -> sellable rises back to 2 on public detail
    assert (
        isolated_client.post(
            f"/api/v1/orders/{order_two_id}/cancel",
            json={"reason": "Release held units back to sellable pool."},
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 200
    )
    pub_restored = isolated_client.get(f"/api/v1/diamonds/{d_pub_id}")
    assert pub_restored.status_code == 200
    assert pub_restored.json()["quantity_available"] == 2

    # 2. M1: Enquiry creation with expired quotation keeps Diamond lock & rolls back cleanly on failure
    enq_m1 = isolated_client.post(
        "/api/v1/enquiries",
        json={
            "diamond_id": d_q_id,
            "enquiry_type": "price_quote",
            "requested_quantity": 2,
            "subject": "Initial quote for M1 atomicity test",
            "buyer_notes": "Checking quote expiry rollback.",
        },
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert enq_m1.status_code == 201
    enq_m1_id = uuid.UUID(enq_m1.json()["enquiry"]["id"])
    q_m1_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{enq_m1_id}/quotations",
        json={
            "quoted_price_per_carat": "300000.0000",
            "currency": "INR",
            "valid_until": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        },
        headers={"Authorization": f"Bearer {sup1_token}"},
    )
    assert q_m1_res.status_code == 201
    q_m1_row = db_session.scalar(
        select(DiamondQuotation).where(DiamondQuotation.enquiry_id == enq_m1_id)
    )
    q_m1_row.valid_until = datetime.now(UTC) - timedelta(hours=1)
    db_session.commit()

    # Fail new enquiry creation because requested_quantity (10) > sellable (4):
    # because expiry reconciliation no longer commits early, old enquiry must NOT stay half-committed as EXPIRED.
    fail_enq = isolated_client.post(
        "/api/v1/enquiries",
        json={
            "diamond_id": d_q_id,
            "enquiry_type": "bulk_parcel",
            "requested_quantity": 10,
            "subject": "Over-quantity should roll back atomically",
            "buyer_notes": "Should fail with 409 without partial expiry commit.",
        },
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert fail_enq.status_code == 409
    db_session.expire_all()
    assert db_session.get(DiamondEnquiry, enq_m1_id).status == EnquiryStatus.QUOTED

    # Retry with valid quantity (2) -> expires old enquiry AND creates new OPEN enquiry atomically
    ok_enq = isolated_client.post(
        "/api/v1/enquiries",
        json={
            "diamond_id": d_q_id,
            "enquiry_type": "price_quote",
            "requested_quantity": 2,
            "subject": "Valid re-enquiry after expired quote",
            "buyer_notes": "Should commit atomically.",
        },
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert ok_enq.status_code == 201
    enq_ok_id = ok_enq.json()["enquiry"]["id"]
    db_session.expire_all()
    assert db_session.get(DiamondEnquiry, enq_m1_id).status == EnquiryStatus.EXPIRED

    # 3. Cross-scope B2B vs Personal quotation authorization & Mixed catalogue + quotation order
    # Accept personal quote on d_q_id
    q2_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{enq_ok_id}/quotations",
        json={
            "quoted_price_per_carat": "250000.0000",
            "currency": "INR",
            "valid_until": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        },
        headers={"Authorization": f"Bearer {sup1_token}"},
    )
    assert q2_res.status_code == 201
    q2_id = q2_res.json()["enquiry"]["active_quotation"]["id"]
    assert (
        isolated_client.post(
            f"/api/v1/enquiries/{enq_ok_id}/respond",
            json={"decision": "accepted"},
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 200
    )

    # Personal quote cannot be converted inside a B2B order (403)
    assert (
        isolated_client.post(
            "/api/v1/orders",
            json={
                "buyer_business_id": str(b2b_org.id),
                "items": [{"source_type": "quotation", "diamond_id": d_q_id, "quotation_id": q2_id}],
                "shipping_address": _shipping_payload(),
            },
            headers={"Authorization": f"Bearer {buyer_token}", "Idempotency-Key": "cross-scope-pers-to-b2b"},
        ).status_code
        == 403
    )

    # Create and accept a B2B quote on d_pub_id, verify personal conversion is rejected (403)
    b2b_enq = isolated_client.post(
        "/api/v1/enquiries",
        json={
            "buyer_business_id": str(b2b_org.id),
            "diamond_id": d_pub_id,
            "enquiry_type": "price_quote",
            "requested_quantity": 1,
            "subject": "B2B quote isolation check",
            "buyer_notes": "B2B quote on available unit.",
        },
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert b2b_enq.status_code == 201
    b2b_enq_id = b2b_enq.json()["enquiry"]["id"]
    b2b_q = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz1_id}/enquiries/{b2b_enq_id}/quotations",
        json={
            "quoted_price_per_carat": "95000.0000",
            "currency": "INR",
            "valid_until": (datetime.now(UTC) + timedelta(days=2)).isoformat(),
        },
        headers={"Authorization": f"Bearer {sup1_token}"},
    )
    assert b2b_q.status_code == 201
    b2b_q_id = b2b_q.json()["enquiry"]["active_quotation"]["id"]
    assert (
        isolated_client.post(
            f"/api/v1/enquiries/{b2b_enq_id}/respond",
            json={"decision": "accepted"},
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 200
    )

    assert (
        isolated_client.post(
            "/api/v1/orders",
            json={
                "items": [{"source_type": "quotation", "diamond_id": d_pub_id, "quotation_id": b2b_q_id}],
                "shipping_address": _shipping_payload(),
            },
            headers={"Authorization": f"Bearer {buyer_token}", "Idempotency-Key": "cross-scope-b2b-to-pers"},
        ).status_code
        == 403
    )

    # Suspended B2B colleague cannot convert B2B quote (403)
    colleague_mem = db_session.scalar(
        select(BusinessMembership).where(
            BusinessMembership.business_account_id == b2b_org.id,
            BusinessMembership.user_id == uuid.UUID(colleague_user["id"]),
        )
    )
    colleague_mem.status = MembershipStatus.SUSPENDED
    db_session.commit()
    assert (
        isolated_client.post(
            "/api/v1/orders",
            json={
                "buyer_business_id": str(b2b_org.id),
                "items": [{"source_type": "quotation", "diamond_id": d_pub_id, "quotation_id": b2b_q_id}],
                "shipping_address": _shipping_payload(),
            },
            headers={"Authorization": f"Bearer {colleague_token}", "Idempotency-Key": "removed-member-conv-01"},
        ).status_code
        == 403
    )

    # Post-acceptance diamond unavailability invalidation -> 409 on order conversion
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz1_id}/diamonds/{d_pub_id}/availability",
            json={"is_available": False},
            headers={"Authorization": f"Bearer {sup1_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.post(
            "/api/v1/orders",
            json={
                "buyer_business_id": str(b2b_org.id),
                "items": [{"source_type": "quotation", "diamond_id": d_pub_id, "quotation_id": b2b_q_id}],
                "shipping_address": _shipping_payload(),
            },
            headers={"Authorization": f"Bearer {buyer_token}", "Idempotency-Key": "post-accept-paused-01"},
        ).status_code
        == 409
    )

    # Mixed catalogue + quotation order under same Supplier 1 + cross-supplier catalogue
    # Restore availability on d_pub_id? Skip — d_pub_id has 1 reserved; pick d_pub_id as catalogue (1 unit) is available if unpaused:
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz1_id}/diamonds/{d_pub_id}/availability",
            json={"is_available": True},
            headers={"Authorization": f"Bearer {sup1_token}"},
        ).status_code
        == 200
    )
    mixed_res = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {"source_type": "catalogue", "diamond_id": d_pub_id, "quantity": 1},
                {"source_type": "quotation", "diamond_id": d_q_id, "quotation_id": q2_id},
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={"Authorization": f"Bearer {buyer_token}", "Idempotency-Key": "mixed-cat-and-quote-01"},
    )
    assert mixed_res.status_code == 201, mixed_res.text
    assert len(mixed_res.json()["supplier_orders"]) == 1
    assert len(mixed_res.json()["supplier_orders"][0]["items"]) == 2
    expected_cat = Decimal("200000.00")
    expected_quote = Decimal(q2_res.json()["enquiry"]["active_quotation"]["quoted_total_price"])
    assert Decimal(mixed_res.json()["total_amount"]) == expected_cat + expected_quote

    # 4. Priority 5 #2: Controlled 422 responses for Numeric(14,2) overflow and rounding-to-zero unit price
    overflow_res = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [{"source_type": "catalogue", "diamond_id": d_huge_id, "quantity": 25}],
            "shipping_address": _shipping_payload(),
        },
        headers={"Authorization": f"Bearer {buyer_token}", "Idempotency-Key": "overflow-422-check-01"},
    )
    assert overflow_res.status_code == 422

    # Synthetic accepted quotation whose quoted_total_price (1.00) / requested_quantity (500) rounds to 0.00
    d_tiny_row = db_session.get(Diamond, uuid.UUID(d_tiny_id))
    tiny_enq = DiamondEnquiry(
        enquiry_code="ENQ-TINY001",
        diamond_id=uuid.UUID(d_tiny_id),
        supplier_profile_id=d_tiny_row.supplier_profile_id,
        buyer_user_id=uuid.UUID(buyer_user["id"]),
        enquiry_type="bulk_parcel",
        requested_quantity=500,
        subject="Tiny rounding test",
        buyer_notes="Synthetic rounding boundary test.",
        status=EnquiryStatus.ACCEPTED,
        accepted_at=datetime.now(UTC),
    )
    db_session.add(tiny_enq)
    db_session.flush()
    tiny_quote = DiamondQuotation(
        enquiry_id=tiny_enq.id,
        supplier_user_id=None,
        version=1,
        currency="INR",
        quoted_price_per_carat=Decimal("0.0020"),
        quoted_total_price=Decimal("1.00"),
        valid_until=datetime.now(UTC) + timedelta(days=1),
        status=QuotationStatus.ACCEPTED,
    )
    db_session.add(tiny_quote)
    db_session.commit()

    tiny_res = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {
                    "source_type": "quotation",
                    "diamond_id": d_tiny_id,
                    "quotation_id": str(tiny_quote.id),
                }
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={"Authorization": f"Bearer {buyer_token}", "Idempotency-Key": "tiny-round-422-01"},
    )
    assert tiny_res.status_code == 422

    # Auth boundaries: unauthenticated -> 401
    assert isolated_client.get("/api/v1/orders").status_code == 401


def test_admin_order_restrictions_invalid_idempotency_keys_and_mixed_currency_orders(
    isolated_client, db_session
):
    """Verify Admin 403 on all buyer order routes, invalid Idempotency-Key 422s, and mixed-currency 422."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="cov_adm@khushi.in"
    )
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="cov_sup@khushi.in",
        legal_name="Coverage Gems LLP",
        display_name="Coverage Gems",
        admin_token=admin_token,
    )
    d_inr_id = _create_published_diamond(
        isolated_client,
        sup_token=sup_token,
        biz_id=biz_id,
        admin_token=admin_token,
        sku="COV-INR-1",
        quantity_available=2,
    )

    # Create and publish a USD diamond to verify mixed-currency rejection
    d_usd_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={
            **_sample_diamond_payload("COV-USD-1"),
            "title": "1.50ct D VVS1 USD Listing",
            "currency": "USD",
            "price_per_carat": "5000.0000",
            "quantity_available": 2,
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert d_usd_res.status_code == 201, d_usd_res.text
    d_usd_id = d_usd_res.json()["id"]
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{d_usd_id}/certifications",
            json={"lab_name": "GIA", "certificate_number": "GIA-COV-USD-1"},
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 201
    )
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{d_usd_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.post(
            f"/api/v1/admin/diamonds/{d_usd_id}/moderate",
            json={"decision": "published"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 200
    )

    buyer_token, _ = _register_and_login(
        isolated_client,
        email="cov_buyer@khushi.in",
        full_name="Coverage Buyer",
        role="customer",
    )

    # 1. Invalid Idempotency-Key values must return 422 without creating orders or reservations
    single_item_payload = {
        "items": [{"source_type": "catalogue", "diamond_id": d_inr_id, "quantity": 1}],
        "shipping_address": _shipping_payload(),
    }

    # Missing header -> 422
    assert (
        isolated_client.post(
            "/api/v1/orders",
            json=single_item_payload,
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 422
    )

    for bad_key in (
        "",
        "   short  ",
        "too-sht",
        "x" * 129,
        "bad-ctrl-\t-key-01",
    ):
        bad_res = isolated_client.post(
            "/api/v1/orders",
            json=single_item_payload,
            headers={
                "Authorization": f"Bearer {buyer_token}",
                "Idempotency-Key": bad_key,
            },
        )
        assert bad_res.status_code == 422, f"Expected 422 for key={bad_key!r}, got {bad_res.status_code}"

    # 2. Mixed-currency order (INR + USD) must return 422 cleanly with zero order or reservation side effects
    mixed_curr_res = isolated_client.post(
        "/api/v1/orders",
        json={
            "items": [
                {"source_type": "catalogue", "diamond_id": d_inr_id, "quantity": 1},
                {"source_type": "catalogue", "diamond_id": d_usd_id, "quantity": 1},
            ],
            "shipping_address": _shipping_payload(),
        },
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": "mixed-currency-422-01",
        },
    )
    assert mixed_curr_res.status_code == 422
    db_session.expire_all()
    assert db_session.scalar(select(func.count(Order.id))) == 0
    assert db_session.get(Diamond, uuid.UUID(d_inr_id)).quantity_reserved == 0
    assert db_session.get(Diamond, uuid.UUID(d_usd_id)).quantity_reserved == 0

    # Create one valid buyer order so admin detail/cancel 403 checks hit real record IDs too
    valid_ord_res = isolated_client.post(
        "/api/v1/orders",
        json=single_item_payload,
        headers={
            "Authorization": f"Bearer {buyer_token}",
            "Idempotency-Key": "valid-buyer-order-01",
        },
    )
    assert valid_ord_res.status_code == 201
    valid_ord_id = valid_ord_res.json()["id"]

    # 3. Admin role must receive 403 on every buyer order endpoint without mutating orders or stock
    assert (
        isolated_client.post(
            "/api/v1/orders",
            json=single_item_payload,
            headers={
                "Authorization": f"Bearer {admin_token}",
                "Idempotency-Key": "admin-blocked-order-01",
            },
        ).status_code
        == 403
    )
    assert (
        isolated_client.get(
            "/api/v1/orders",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.get(
            f"/api/v1/orders/{valid_ord_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.post(
            f"/api/v1/orders/{valid_ord_id}/cancel",
            json={"reason": "Admin should not use buyer cancel route."},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 403
    )

    db_session.expire_all()
    assert db_session.scalar(select(func.count(Order.id))) == 1
    assert db_session.get(Order, uuid.UUID(valid_ord_id)).order_status == OrderStatus.PENDING_PAYMENT
    assert db_session.get(Diamond, uuid.UUID(d_inr_id)).quantity_reserved == 1
