"""Isolated test-database reset and seed CLI for Playwright tests.

Strictly operates on khushi_marketplace_test only.
"""

import argparse
from datetime import UTC, datetime
from decimal import Decimal
import os
from pathlib import Path
import sys

from sqlalchemy import text

EXPECTED_TEST_DB_NAME = "khushi_marketplace_test"
TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    f"postgresql+psycopg://diksha6706@127.0.0.1:5432/{EXPECTED_TEST_DB_NAME}",
)
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["APP_ENV"] = "test"
os.environ.setdefault(
    "JWT_SECRET_KEY", "e2e_test_only_secret_key_that_is_over_32_characters_long"
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from tests.conftest import (  # noqa: E402
    TestSessionLocal,
    _assert_safe_test_database_url,
    _verify_live_db_name,
    test_engine,
)
from app.core.security import hash_password  # noqa: E402
from app.models.business import (  # noqa: E402
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
    BusinessType,
    MembershipStatus,
    OnboardingStatus,
)
from app.models.diamond import (  # noqa: E402
    Diamond,
    DiamondCertification,
    DiamondClarity,
    DiamondColor,
    DiamondFluorescence,
    DiamondGrade,
    DiamondListingStatus,
    DiamondOrigin,
    DiamondShape,
    LabName,
)
from app.models.supplier import SupplierProfile, SupplierVerificationStatus  # noqa: E402
from app.models.user import PlatformRole, User, UserStatus  # noqa: E402


def reset_test_db() -> None:
    _assert_safe_test_database_url(TEST_DATABASE_URL)
    _verify_live_db_name()
    with test_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE "
                "email_deliveries, "
                "notifications, "
                "settlement_line_items, "
                "settlement_batches, "
                "ledger_entries, "
                "ledger_transactions, "
                "ledger_accounts, "
                "commission_configs, "
                "payment_refunds, "
                "payment_webhook_events, "
                "payment_attempts, "
                "inventory_reservations, "
                "order_items, "
                "supplier_orders, "
                "orders, "
                "diamond_quotations, "
                "diamond_enquiries, "
                "diamond_media, "
                "diamond_certifications, "
                "diamonds, "
                "supplier_documents, "
                "supplier_profiles, "
                "audit_logs, "
                "documents, "
                "refresh_tokens, "
                "business_memberships, "
                "business_accounts, "
                "users "
                "RESTART IDENTITY CASCADE"
            )
        )


def seed_admin_user() -> None:
    _verify_live_db_name()
    with TestSessionLocal() as db:
        existing = db.query(User).filter(User.email == "admin.e2e@khushi.in").first()
        if existing:
            return
        admin = User(
            email="admin.e2e@khushi.in",
            password_hash=hash_password("AdminE2EPass1"),
            full_name="KHUSHI E2E Admin",
            role=PlatformRole.ADMIN,
            status=UserStatus.ACTIVE,
            is_email_verified=True,
        )
        db.add(admin)
        db.commit()


def seed_published_diamonds() -> None:
    _verify_live_db_name()
    with TestSessionLocal() as db:
        sup_user = User(
            email="supplier.e2e@khushi.in",
            password_hash=hash_password("SupE2EPass1"),
            full_name="Mehta Atelier",
            role=PlatformRole.SUPPLIER,
            status=UserStatus.ACTIVE,
            is_email_verified=True,
        )
        db.add(sup_user)
        db.flush()

        biz = BusinessAccount(
            account_type=BusinessType.SUPPLIER,
            legal_name="Mehta Atelier Diamond House LLP",
            country="IN",
            default_currency="INR",
            onboarding_status=OnboardingStatus.APPROVED,
            is_active=True,
        )
        db.add(biz)
        db.flush()

        db.add(
            BusinessMembership(
                business_account_id=biz.id,
                user_id=sup_user.id,
                member_role=BusinessMembershipRole.OWNER,
                status=MembershipStatus.ACTIVE,
                added_by_user_id=sup_user.id,
            )
        )

        profile = SupplierProfile(
            business_account_id=biz.id,
            display_name="Mehta Atelier",
            origin_hub="Mumbai BDB",
            verification_status=SupplierVerificationStatus.APPROVED,
            submitted_at=datetime.now(UTC),
            reviewed_at=datetime.now(UTC),
        )
        db.add(profile)
        db.flush()

        natural_stone = Diamond(
            supplier_profile_id=profile.id,
            created_by_user_id=sup_user.id,
            sku="E2E-NAT-01",
            title="1.52ct D VVS1 Round Brilliant",
            origin_type=DiamondOrigin.NATURAL,
            shape=DiamondShape.ROUND,
            carat=Decimal("1.520"),
            color=DiamondColor.D,
            clarity=DiamondClarity.VVS1,
            cut=DiamondGrade.IDEAL,
            polish=DiamondGrade.EXCELLENT,
            symmetry=DiamondGrade.EXCELLENT,
            fluorescence=DiamondFluorescence.NONE,
            currency="INR",
            price_per_carat=Decimal("425000.0000"),
            total_price=Decimal("646000.00"),
            quantity_available=1,
            is_available=True,
            listing_status=DiamondListingStatus.PUBLISHED,
            published_at=datetime.now(UTC),
            is_demo=False,
        )
        lab_stone = Diamond(
            supplier_profile_id=profile.id,
            created_by_user_id=sup_user.id,
            sku="E2E-LAB-02",
            title="2.10ct E IF Emerald Cut",
            origin_type=DiamondOrigin.LAB_GROWN,
            shape=DiamondShape.EMERALD,
            carat=Decimal("2.100"),
            color=DiamondColor.E,
            clarity=DiamondClarity.IF,
            polish=DiamondGrade.EXCELLENT,
            symmetry=DiamondGrade.EXCELLENT,
            fluorescence=DiamondFluorescence.NONE,
            currency="INR",
            price_per_carat=Decimal("90000.0000"),
            total_price=Decimal("189000.00"),
            quantity_available=1,
            is_available=True,
            listing_status=DiamondListingStatus.PUBLISHED,
            published_at=datetime.now(UTC),
            is_demo=False,
        )
        db.add_all([natural_stone, lab_stone])
        db.flush()

        db.add_all(
            [
                DiamondCertification(
                    diamond_id=natural_stone.id,
                    lab_name=LabName.GIA,
                    certificate_number="GIA-E2E-1001",
                ),
                DiamondCertification(
                    diamond_id=lab_stone.id,
                    lab_name=LabName.IGI,
                    certificate_number="IGI-E2E-2002",
                ),
            ]
        )
        db.commit()


def seed_supplier_inventory_fixtures() -> None:
    """Seed an approved supplier with 1 Published Natural and 1 Rejected Lab-Grown diamond."""
    _verify_live_db_name()
    with TestSessionLocal() as db:
        sup_user = User(
            email="supplier.e2e@khushi.in",
            password_hash=hash_password("SupE2EPass1"),
            full_name="Mehta Atelier",
            role=PlatformRole.SUPPLIER,
            status=UserStatus.ACTIVE,
            is_email_verified=True,
        )
        db.add(sup_user)
        db.flush()

        biz = BusinessAccount(
            account_type=BusinessType.SUPPLIER,
            legal_name="Mehta Atelier Diamond House LLP",
            country="IN",
            default_currency="INR",
            onboarding_status=OnboardingStatus.APPROVED,
            is_active=True,
        )
        db.add(biz)
        db.flush()

        db.add(
            BusinessMembership(
                business_account_id=biz.id,
                user_id=sup_user.id,
                member_role=BusinessMembershipRole.OWNER,
                status=MembershipStatus.ACTIVE,
                added_by_user_id=sup_user.id,
            )
        )

        profile = SupplierProfile(
            business_account_id=biz.id,
            display_name="Mehta Atelier",
            origin_hub="Mumbai BDB",
            verification_status=SupplierVerificationStatus.APPROVED,
            submitted_at=datetime.now(UTC),
            reviewed_at=datetime.now(UTC),
        )
        db.add(profile)
        db.flush()

        pub_stone = Diamond(
            supplier_profile_id=profile.id,
            created_by_user_id=sup_user.id,
            sku="E2E-NAT-01",
            title="1.52ct D VVS1 Round Brilliant",
            origin_type=DiamondOrigin.NATURAL,
            shape=DiamondShape.ROUND,
            carat=Decimal("1.520"),
            color=DiamondColor.D,
            clarity=DiamondClarity.VVS1,
            cut=DiamondGrade.IDEAL,
            polish=DiamondGrade.EXCELLENT,
            symmetry=DiamondGrade.EXCELLENT,
            fluorescence=DiamondFluorescence.NONE,
            currency="INR",
            price_per_carat=Decimal("425000.0000"),
            total_price=Decimal("646000.00"),
            quantity_available=1,
            is_available=True,
            listing_status=DiamondListingStatus.PUBLISHED,
            published_at=datetime.now(UTC),
            is_demo=False,
        )
        rej_stone = Diamond(
            supplier_profile_id=profile.id,
            created_by_user_id=sup_user.id,
            sku="E2E-LAB-02",
            title="2.10ct E IF Emerald Cut",
            origin_type=DiamondOrigin.LAB_GROWN,
            shape=DiamondShape.EMERALD,
            carat=Decimal("2.100"),
            color=DiamondColor.E,
            clarity=DiamondClarity.IF,
            polish=DiamondGrade.EXCELLENT,
            symmetry=DiamondGrade.EXCELLENT,
            fluorescence=DiamondFluorescence.NONE,
            currency="INR",
            price_per_carat=Decimal("90000.0000"),
            total_price=Decimal("189000.00"),
            quantity_available=1,
            is_available=True,
            listing_status=DiamondListingStatus.REJECTED,
            moderation_reason="Please attach higher-resolution IGI certificate PDF.",
            is_demo=False,
        )
        db.add_all([pub_stone, rej_stone])
        db.flush()

        db.add_all(
            [
                DiamondCertification(
                    diamond_id=pub_stone.id,
                    lab_name=LabName.GIA,
                    certificate_number="GIA-E2E-1001",
                ),
                DiamondCertification(
                    diamond_id=rej_stone.id,
                    lab_name=LabName.IGI,
                    certificate_number="IGI-E2E-2002",
                ),
            ]
        )
        db.commit()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=[
            "reset",
            "seed-admin",
            "ensure-admin",
            "seed-catalogue",
            "seed-supplier-inventory",
        ],
    )
    args = parser.parse_args()

    if args.action == "reset":
        reset_test_db()
    elif args.action == "seed-admin":
        reset_test_db()
        seed_admin_user()
    elif args.action == "ensure-admin":
        seed_admin_user()
    elif args.action == "seed-catalogue":
        reset_test_db()
        seed_published_diamonds()
    elif args.action == "seed-supplier-inventory":
        reset_test_db()
        seed_supplier_inventory_fixtures()


if __name__ == "__main__":
    main()
