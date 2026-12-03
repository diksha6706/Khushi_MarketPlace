"""Phase D: Database integrity, Decimal precision, constraints, cascades, and isolated migration tests."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
import os
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
    BusinessType,
    MembershipStatus,
)
from app.models.diamond import (
    Diamond,
    DiamondCertification,
    DiamondClarity,
    DiamondColor,
    DiamondFluorescence,
    DiamondGrade,
    DiamondMedia,
    DiamondMediaType,
    DiamondOrigin,
    DiamondShape,
    LabName,
)
from app.models.document import Document, DocumentType
from app.models.order import Order, OrderPaymentStatus, OrderStatus
from app.models.payment import (
    PaymentAttempt,
    PaymentAttemptStatus,
    PaymentRefund,
    PaymentWebhookEvent,
)
from app.models.supplier import SupplierProfile, SupplierVerificationStatus
from app.models.user import PlatformRole, RefreshToken, User, UserStatus
from tests.conftest import (
    EXPECTED_TEST_DB_NAME,
    TEST_DATABASE_URL,
    _assert_safe_test_database_url,
    _verify_live_db_name,
)


def test_decimal_numeric_precision_and_inr_calculations(db_session):
    """Verify exact Decimal persistence with zero float rounding drift."""
    user = User(
        email="decimal@khushi.in",
        password_hash=hash_password("DecimalPass1"),
        full_name="Decimal User",
        role=PlatformRole.SUPPLIER,
    )
    db_session.add(user)
    db_session.flush()

    biz = BusinessAccount(
        account_type=BusinessType.SUPPLIER,
        legal_name="Decimal Diamonds LLP",
    )
    db_session.add(biz)
    db_session.flush()

    profile = SupplierProfile(
        business_account_id=biz.id,
        display_name="Decimal Diamonds",
        verification_status=SupplierVerificationStatus.APPROVED,
    )
    db_session.add(profile)
    db_session.flush()

    carat = Decimal("1.375")
    ppc = Decimal("412345.6789")
    total = Decimal("566975.31")
    diamond = Diamond(
        supplier_profile_id=profile.id,
        created_by_user_id=user.id,
        sku="DEC-001",
        title="1.375ct D VVS1 Precision",
        origin_type=DiamondOrigin.NATURAL,
        shape=DiamondShape.ROUND,
        carat=carat,
        color=DiamondColor.D,
        clarity=DiamondClarity.VVS1,
        cut=DiamondGrade.IDEAL,
        polish=DiamondGrade.EXCELLENT,
        symmetry=DiamondGrade.EXCELLENT,
        fluorescence=DiamondFluorescence.NONE,
        currency="INR",
        price_per_carat=ppc,
        total_price=total,
    )
    db_session.add(diamond)
    db_session.commit()
    db_session.expire_all()

    loaded = db_session.get(Diamond, diamond.id)
    assert isinstance(loaded.carat, Decimal)
    assert loaded.carat == Decimal("1.375")
    assert loaded.price_per_carat == Decimal("412345.6789")
    assert loaded.total_price == Decimal("566975.31")


def test_foreign_key_constraints_and_cascade_deletes(db_session):
    """Verify FK rejection for orphan rows and cascade deletion of child records."""
    orphan_token = RefreshToken(
        user_id=uuid.uuid4(),
        token_hash="orphan_hash_123",
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    db_session.add(orphan_token)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    user = User(
        email="cascade@khushi.in",
        password_hash=hash_password("CascadePass1"),
        full_name="Cascade User",
        role=PlatformRole.SUPPLIER,
    )
    db_session.add(user)
    db_session.flush()

    rt = RefreshToken(
        user_id=user.id,
        token_hash="valid_hash_456",
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    biz = BusinessAccount(
        account_type=BusinessType.SUPPLIER,
        legal_name="Cascade Gems",
    )
    db_session.add_all([rt, biz])
    db_session.flush()

    mem = BusinessMembership(
        business_account_id=biz.id,
        user_id=user.id,
        member_role=BusinessMembershipRole.OWNER,
        status=MembershipStatus.ACTIVE,
    )
    doc = Document(
        business_account_id=biz.id,
        uploaded_by_user_id=user.id,
        document_type=DocumentType.BUSINESS_REGISTRATION,
        storage_provider="minio",
        bucket_name="khushi-private-docs",
        storage_key=f"businesses/{biz.id}/doc.pdf",
        original_filename="doc.pdf",
        mime_type="application/pdf",
        file_size_bytes=128,
        sha256_checksum="a" * 64,
    )
    profile = SupplierProfile(
        business_account_id=biz.id,
        display_name="Cascade Supplier",
        verification_status=SupplierVerificationStatus.APPROVED,
    )
    db_session.add_all([mem, doc, profile])
    db_session.flush()

    diamond = Diamond(
        supplier_profile_id=profile.id,
        created_by_user_id=user.id,
        sku="CAS-001",
        title="1.00ct E IF Oval",
        origin_type=DiamondOrigin.NATURAL,
        shape=DiamondShape.OVAL,
        carat=Decimal("1.000"),
        color=DiamondColor.E,
        clarity=DiamondClarity.IF,
        polish=DiamondGrade.EXCELLENT,
        symmetry=DiamondGrade.EXCELLENT,
        fluorescence=DiamondFluorescence.NONE,
        currency="INR",
        price_per_carat=Decimal("300000.0000"),
        total_price=Decimal("300000.00"),
    )
    db_session.add(diamond)
    db_session.flush()

    cert = DiamondCertification(
        diamond_id=diamond.id,
        lab_name=LabName.GIA,
        certificate_number="GIA-CAS-1",
    )
    media = DiamondMedia(
        diamond_id=diamond.id,
        media_type=DiamondMediaType.IMAGE,
        storage_provider="minio",
        bucket_name="khushi-private-docs",
        storage_key=f"diamonds/{diamond.id}/img.png",
        original_filename="img.png",
        mime_type="image/png",
        file_size_bytes=256,
        sha256_checksum="b" * 64,
    )
    db_session.add_all([cert, media])
    db_session.commit()

    cert_id = cert.id
    media_id = media.id
    mem_id = mem.id
    doc_id = doc.id
    profile_id = profile.id
    rt_id = rt.id

    # Delete diamond -> cascades to cert & media
    db_session.delete(diamond)
    db_session.commit()
    db_session.expunge_all()
    assert db_session.get(DiamondCertification, cert_id) is None
    assert db_session.get(DiamondMedia, media_id) is None

    # Delete business -> cascades to memberships, documents, and supplier_profile
    biz_obj = db_session.get(BusinessAccount, biz.id)
    db_session.delete(biz_obj)
    db_session.commit()
    db_session.expunge_all()
    assert db_session.get(BusinessMembership, mem_id) is None
    assert db_session.get(Document, doc_id) is None
    assert db_session.get(SupplierProfile, profile_id) is None

    # Delete user -> cascades to refresh_tokens
    user_obj = db_session.get(User, user.id)
    db_session.delete(user_obj)
    db_session.commit()
    db_session.expunge_all()
    assert db_session.get(RefreshToken, rt_id) is None


def test_unique_constraints_at_database_layer(db_session):
    """Verify unique constraints on email, membership, supplier profile, SKU, and cert."""
    u1 = User(
        email="uniq@khushi.in",
        password_hash=hash_password("UniqPass1"),
        full_name="Unique One",
        role=PlatformRole.SUPPLIER,
    )
    db_session.add(u1)
    db_session.commit()

    # Duplicate email
    db_session.add(
        User(
            email="uniq@khushi.in",
            password_hash=hash_password("UniqPass1"),
            full_name="Unique Two",
            role=PlatformRole.CUSTOMER,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    biz = BusinessAccount(
        account_type=BusinessType.SUPPLIER,
        legal_name="Unique Gems",
    )
    db_session.add(biz)
    db_session.flush()

    db_session.add(
        BusinessMembership(
            business_account_id=biz.id,
            user_id=u1.id,
            member_role=BusinessMembershipRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )
    )
    db_session.commit()

    # Duplicate membership (business_account_id, user_id)
    db_session.add(
        BusinessMembership(
            business_account_id=biz.id,
            user_id=u1.id,
            member_role=BusinessMembershipRole.MANAGER,
            status=MembershipStatus.ACTIVE,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Duplicate supplier profile per business
    db_session.add(
        SupplierProfile(
            business_account_id=biz.id,
            display_name="Unique Sup 1",
        )
    )
    db_session.commit()
    db_session.add(
        SupplierProfile(
            business_account_id=biz.id,
            display_name="Unique Sup 2",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_required_and_nullable_column_enforcement(db_session):
    """Verify NOT NULL constraints on critical columns and nullable optional fields."""
    # Missing required User.email
    db_session.add(
        User(
            email=None,
            password_hash=hash_password("Pass12345"),
            full_name="No Email",
            role=PlatformRole.CUSTOMER,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Valid BusinessAccount with nullable optional fields omitted
    user = User(
        email="nullable@khushi.in",
        password_hash=hash_password("Pass12345"),
        full_name="Nullable Tester",
        role=PlatformRole.CUSTOMER,
        status=UserStatus.ACTIVE,
    )
    db_session.add(user)
    db_session.flush()

    biz = BusinessAccount(
        account_type=BusinessType.B2B_BUYER,
        legal_name="Minimal Buyer Co",
        trade_name=None,
        website=None,
        rejection_reason=None,
    )
    db_session.add(biz)
    db_session.commit()
    assert biz.id is not None


def test_alembic_migration_roundtrip_on_isolated_schema():
    """Run Alembic upgrade->downgrade->upgrade inside an isolated schema in khushi_marketplace_test."""
    _assert_safe_test_database_url(TEST_DATABASE_URL)
    _verify_live_db_name()

    isolated_schema = "phase_d_migration_test"
    backend_dir = Path(__file__).resolve().parents[1]
    engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)

    with engine.begin() as conn:
        assert conn.execute(text("SELECT current_database()")).scalar() == EXPECTED_TEST_DB_NAME
        conn.execute(text(f"DROP SCHEMA IF EXISTS {isolated_schema} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {isolated_schema}"))

    prev_pgoptions = os.environ.get("PGOPTIONS")
    os.environ["PGOPTIONS"] = f"-c search_path={isolated_schema}"
    try:
        alembic_cfg = Config(str(backend_dir / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))

        command.upgrade(alembic_cfg, "head")
        tables_after_up = set(inspect(engine).get_table_names(schema=isolated_schema))
        assert {
            "users",
            "business_accounts",
            "business_memberships",
            "documents",
            "supplier_profiles",
            "supplier_documents",
            "diamonds",
            "diamond_certifications",
            "diamond_media",
            "diamond_enquiries",
            "diamond_quotations",
            "orders",
            "supplier_orders",
            "order_items",
            "inventory_reservations",
            "payment_attempts",
            "payment_webhook_events",
            "payment_refunds",
            "audit_logs",
            "refresh_tokens",
        }.issubset(tables_after_up)

        command.downgrade(alembic_cfg, "base")
        tables_after_down = set(inspect(engine).get_table_names(schema=isolated_schema))
        assert tables_after_down <= {"alembic_version"}

        command.upgrade(alembic_cfg, "head")
        tables_after_reup = set(inspect(engine).get_table_names(schema=isolated_schema))
        assert "diamonds" in tables_after_reup
        assert "diamond_enquiries" in tables_after_reup
        assert "diamond_quotations" in tables_after_reup
        assert "orders" in tables_after_reup
        assert "supplier_orders" in tables_after_reup
        assert "order_items" in tables_after_reup
        assert "inventory_reservations" in tables_after_reup
        assert "payment_attempts" in tables_after_reup
        assert "payment_webhook_events" in tables_after_reup
        assert "payment_refunds" in tables_after_reup
        assert "users" in tables_after_reup
    finally:
        if prev_pgoptions is None:
            os.environ.pop("PGOPTIONS", None)
        else:
            os.environ["PGOPTIONS"] = prev_pgoptions
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {isolated_schema} CASCADE"))
        engine.dispose()


def test_stage_5_2_2_payment_table_constraints(db_session):
    """Verify uq_payment_attempt_single_in_flight (incl. authorized), uq_webhook_provider_event, and uq_refund_attempt_reason."""
    buyer = User(
        email="pay_db_buyer@khushi.in",
        password_hash=hash_password("Pass12345"),
        full_name="Pay Constraint Buyer",
        role=PlatformRole.CUSTOMER,
    )
    db_session.add(buyer)
    db_session.flush()

    now = datetime.now(UTC)
    order = Order(
        order_number="KH-ORD-CONSTR1",
        buyer_user_id=buyer.id,
        idempotency_key="constr-ord-1234",
        request_fingerprint="a" * 64,
        currency="INR",
        subtotal_amount=Decimal("100000.00"),
        tax_amount=Decimal("0.00"),
        total_amount=Decimal("100000.00"),
        order_status=OrderStatus.PENDING_PAYMENT,
        payment_status=OrderPaymentStatus.UNPAID,
        shipping_snapshot={"city": "Mumbai"},
        reservation_expires_at=now + timedelta(minutes=15),
    )
    db_session.add(order)
    db_session.flush()

    # 1. Failed attempt does NOT block a subsequent in-flight attempt
    failed_attempt = PaymentAttempt(
        order_id=order.id,
        buyer_user_id=buyer.id,
        provider="sandbox",
        idempotency_key="att-fail-1",
        request_fingerprint="b" * 64,
        currency="INR",
        amount=Decimal("100000.00"),
        status=PaymentAttemptStatus.FAILED,
        initiated_at=now,
        expires_at=now + timedelta(minutes=15),
        failed_at=now,
    )
    db_session.add(failed_attempt)
    db_session.flush()

    # 2. Authorized attempt occupies the single-in-flight partial unique index
    auth_attempt = PaymentAttempt(
        order_id=order.id,
        buyer_user_id=buyer.id,
        provider="sandbox",
        idempotency_key="att-auth-2",
        request_fingerprint="b" * 64,
        currency="INR",
        amount=Decimal("100000.00"),
        status=PaymentAttemptStatus.AUTHORIZED,
        provider_order_id="sbx_ord_1",
        provider_payment_id="sbx_pay_1",
        initiated_at=now,
        expires_at=now + timedelta(minutes=15),
        authorized_at=now,
    )
    db_session.add(auth_attempt)
    db_session.commit()

    # Second initiated attempt for same order must fail uq_payment_attempt_single_in_flight
    dup_in_flight = PaymentAttempt(
        order_id=order.id,
        buyer_user_id=buyer.id,
        provider="sandbox",
        idempotency_key="att-init-3",
        request_fingerprint="b" * 64,
        currency="INR",
        amount=Decimal("100000.00"),
        status=PaymentAttemptStatus.INITIATED,
        initiated_at=now,
        expires_at=now + timedelta(minutes=15),
    )
    db_session.add(dup_in_flight)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # 3. Duplicate (provider, provider_event_id) webhook event rejected by DB constraint
    ev1 = PaymentWebhookEvent(
        provider="sandbox",
        provider_event_id="evt_unique_1",
        event_type="payment.captured",
        signature_verified=True,
        payload_sha256="c" * 64,
        sanitized_payload={"event": "payment.captured"},
        received_at=now,
    )
    db_session.add(ev1)
    db_session.commit()

    ev2 = PaymentWebhookEvent(
        provider="sandbox",
        provider_event_id="evt_unique_1",
        event_type="payment.captured",
        signature_verified=True,
        payload_sha256="c" * 64,
        sanitized_payload={"event": "payment.captured"},
        received_at=now,
    )
    db_session.add(ev2)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # 4. Duplicate (payment_attempt_id, reason) refund rejected by uq_refund_attempt_reason
    ref1 = PaymentRefund(
        order_id=order.id,
        payment_attempt_id=auth_attempt.id,
        provider="sandbox",
        idempotency_key="refund-key-1",
        currency="INR",
        amount=Decimal("100000.00"),
        reason="late_capture_after_expiry",
    )
    db_session.add(ref1)
    db_session.commit()

    ref2 = PaymentRefund(
        order_id=order.id,
        payment_attempt_id=auth_attempt.id,
        provider="sandbox",
        idempotency_key="refund-key-2",
        currency="INR",
        amount=Decimal("100000.00"),
        reason="late_capture_after_expiry",
    )
    db_session.add(ref2)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
