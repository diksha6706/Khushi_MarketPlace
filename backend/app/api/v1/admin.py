"""Admin user management and business onboarding verification endpoints."""

import math
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.payments import PaymentProvider, get_payment_provider
from app.core.storage import S3StorageService, get_storage_service
from app.models.audit import AuditLog
from app.models.business import BusinessAccount, BusinessType, OnboardingStatus
from app.models.diamond import Diamond, DiamondListingStatus, DiamondOrigin
from app.models.enquiry import DiamondEnquiry, EnquiryStatus
from app.models.finance import LedgerTransactionType, SettlementStatus
from app.models.order import Order, OrderPaymentStatus, OrderStatus
from app.models.payment import PaymentRefund, PaymentRefundStatus
from app.models.supplier import SupplierProfile, SupplierVerificationStatus
from app.models.user import PlatformRole, User
from app.schemas.auth import AdminUserListResponse, UserPublic, UserStatusUpdateRequest
from app.schemas.business import (
    AdminBusinessListResponse,
    AdminBusinessReviewRequest,
    BusinessOnboardingDetailOut,
)
from app.schemas.diamond import (
    AdminDiamondModerationRequest,
    DiamondAdminDetailOut,
    DiamondListResponse,
    SignedAssetUrlResponse,
)
from app.schemas.enquiry import AdminEnquiryDetailOut, EnquiryListResponse
from app.schemas.finance import (
    AdminAuditLogListResponse,
    AdminAuditLogOut,
    AdminMarketplaceMetricsOut,
    CommissionConfigOut,
    CommissionConfigUpsertRequest,
    CommissionReportRowOut,
    FinancialReconciliationReportOut,
    LedgerTransactionListResponse,
    SettlementBatchCreateRequest,
    SettlementBatchListResponse,
    SettlementBatchOut,
    SettlementCancelRequest,
    SettlementProcessRequest,
)
from app.schemas.order import OrderListResponse, OrderOut
from app.schemas.payment import (
    AdminOrderPaymentDetailOut,
    AdminPaymentRefundListResponse,
    AdminPaymentRefundOut,
    AdminRefundDispatchRequest,
)
from app.schemas.supplier import (
    AdminSupplierListResponse,
    AdminSupplierReviewRequest,
    SupplierDetailOut,
)
from app.services import (
    auth_service,
    business_service,
    diamond_service,
    enquiry_service,
    finance_service,
    order_service,
    payment_service,
    supplier_service,
)

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_roles(PlatformRole.ADMIN))],
)


@router.get(
    "/users",
    response_model=AdminUserListResponse,
    summary="List platform users with pagination (Admin only)",
)
def list_users(
    role: PlatformRole | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> AdminUserListResponse:
    """List users cleanly with deterministic pagination and without sensitive credentials."""
    return auth_service.list_users_for_admin(db, role=role, page=page, page_size=page_size)


@router.patch(
    "/users/{user_id}/status",
    response_model=UserPublic,
    summary="Update a user's account status (Admin only)",
)
def update_user_status(
    user_id: uuid.UUID,
    payload: UserStatusUpdateRequest,
    db: Session = Depends(get_db),
) -> UserPublic:
    """Activate, suspend, or deactivate a user account."""
    user = auth_service.update_user_status(
        db,
        user_id=user_id,
        new_status=payload.status,
    )
    return UserPublic.model_validate(user)


@router.get(
    "/businesses",
    response_model=AdminBusinessListResponse,
    summary="List business onboarding applications for admin verification",
)
def list_business_applications(
    onboarding_status: OnboardingStatus | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> AdminBusinessListResponse:
    """List paginated business accounts optionally filtered by onboarding status."""
    return business_service.list_businesses_for_admin(
        db,
        onboarding_status=onboarding_status,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/businesses/{business_id}",
    response_model=BusinessOnboardingDetailOut,
    summary="Inspect a business onboarding application, documents, and audit history",
)
def get_business_application_detail(
    business_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> BusinessOnboardingDetailOut:
    """Return business onboarding details, submitted documents, and audit log."""
    business = db.get(BusinessAccount, business_id)
    if business is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business account not found.",
        )
    return business_service.get_business_onboarding_detail(db, business=business)


@router.post(
    "/businesses/{business_id}/review",
    response_model=BusinessOnboardingDetailOut,
    summary="Mark under review, approve, or reject a business onboarding application",
)
def review_business_application(
    business_id: uuid.UUID,
    payload: AdminBusinessReviewRequest,
    request: Request,
    admin_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BusinessOnboardingDetailOut:
    """Approve, reject (with reason), or mark under_review a business application."""
    return business_service.review_business_onboarding(
        db,
        business_id=business_id,
        admin_user=admin_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


# --- Supplier Verification Administration ---


@router.get(
    "/suppliers",
    response_model=AdminSupplierListResponse,
    summary="List supplier verification applications (Admin only)",
)
def list_supplier_applications(
    verification_status: SupplierVerificationStatus | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> AdminSupplierListResponse:
    return supplier_service.list_suppliers_for_admin(
        db,
        verification_status=verification_status,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/suppliers/{supplier_profile_id}",
    response_model=SupplierDetailOut,
    summary="Inspect a supplier verification profile, KYC documents, and audit trail",
)
def get_supplier_application_detail(
    supplier_profile_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> SupplierDetailOut:
    profile = db.get(SupplierProfile, supplier_profile_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier profile not found.",
        )
    return supplier_service.get_supplier_detail(db, profile=profile)


@router.post(
    "/suppliers/{supplier_profile_id}/review",
    response_model=SupplierDetailOut,
    summary="Approve, reject, or suspend a supplier profile (Admin only)",
)
def review_supplier_application(
    supplier_profile_id: uuid.UUID,
    payload: AdminSupplierReviewRequest,
    request: Request,
    admin_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SupplierDetailOut:
    return supplier_service.review_supplier_verification(
        db,
        supplier_profile_id=supplier_profile_id,
        admin_user=admin_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


# --- Diamond Listing Moderation ---


@router.get(
    "/diamonds",
    response_model=DiamondListResponse,
    summary="List diamond listings for admin moderation",
)
def list_moderation_diamonds(
    listing_status: DiamondListingStatus | None = Query(default=None),
    origin_type: DiamondOrigin | None = Query(default=None),
    q: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> DiamondListResponse:
    return diamond_service.list_diamonds_for_admin(
        db,
        listing_status=listing_status,
        origin_type=origin_type,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/diamonds/{diamond_id}",
    response_model=DiamondAdminDetailOut,
    summary="Inspect a diamond listing, certificates, media, and audit trail",
)
def get_moderation_diamond_detail(
    diamond_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> DiamondAdminDetailOut:
    return diamond_service.get_diamond_admin_detail(db, diamond_id=diamond_id)


@router.get(
    "/diamonds/{diamond_id}/media/{media_id}/url",
    response_model=SignedAssetUrlResponse,
    summary="Generate short-lived signed URL for admin review of diamond media",
)
def get_moderation_media_url(
    diamond_id: uuid.UUID,
    media_id: uuid.UUID,
    db: Session = Depends(get_db),
    storage: S3StorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> SignedAssetUrlResponse:
    return diamond_service.get_admin_diamond_media_signed_url(
        db,
        diamond_id=diamond_id,
        media_id=media_id,
        storage=storage,
        settings=settings,
    )


@router.get(
    "/diamonds/{diamond_id}/certifications/{cert_id}/url",
    response_model=SignedAssetUrlResponse,
    summary="Generate short-lived signed URL for admin review of diamond certificate file",
)
def get_moderation_cert_url(
    diamond_id: uuid.UUID,
    cert_id: uuid.UUID,
    db: Session = Depends(get_db),
    storage: S3StorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> SignedAssetUrlResponse:
    return diamond_service.get_admin_diamond_cert_signed_url(
        db,
        diamond_id=diamond_id,
        cert_id=cert_id,
        storage=storage,
        settings=settings,
    )


@router.post(
    "/diamonds/{diamond_id}/moderate",
    response_model=DiamondAdminDetailOut,
    summary="Publish, reject, or mark unavailable a submitted diamond listing",
)
def moderate_diamond_listing(
    diamond_id: uuid.UUID,
    payload: AdminDiamondModerationRequest,
    request: Request,
    admin_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DiamondAdminDetailOut:
    return diamond_service.moderate_diamond(
        db,
        diamond_id=diamond_id,
        admin_user=admin_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


# --- Enquiry & Quotation Oversight (Read-Only) ---


@router.get(
    "/enquiries",
    response_model=EnquiryListResponse,
    summary="List platform diamond enquiries and active quotations (Admin only)",
)
def list_admin_enquiries(
    status_filter: EnquiryStatus | None = Query(default=None, alias="status"),
    q: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> EnquiryListResponse:
    return enquiry_service.list_enquiries_for_admin(
        db,
        status_filter=status_filter,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/enquiries/{enquiry_id}",
    response_model=AdminEnquiryDetailOut,
    summary="Inspect enquiry, quotation history, and audit log (Admin only)",
)
def get_admin_enquiry_detail(
    enquiry_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> AdminEnquiryDetailOut:
    return enquiry_service.get_enquiry_admin_detail(db, enquiry_id=enquiry_id)


# --- Payment & Refund Exception Oversight (Admin only) ---


@router.get(
    "/payments/refunds",
    response_model=AdminPaymentRefundListResponse,
    summary="List durable payment refunds including manual-intervention and failed queues (Admin only)",
)
def list_admin_payment_refunds(
    status_filter: PaymentRefundStatus | None = Query(default=None, alias="status"),
    order_id: uuid.UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> AdminPaymentRefundListResponse:
    return payment_service.list_admin_payment_refunds(
        db,
        status_filter=status_filter,
        order_id=order_id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/orders/{order_id}/payments",
    response_model=AdminOrderPaymentDetailOut,
    summary="Inspect order payment attempts, refunds, and allowlisted webhook events (Admin only)",
)
def get_admin_order_payments(
    order_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> AdminOrderPaymentDetailOut:
    return payment_service.get_admin_order_payments(db, order_id=order_id)


@router.post(
    "/payments/refunds/{refund_id}/dispatch",
    response_model=AdminPaymentRefundOut,
    summary="Retry a pending/failed refund or explicitly confirm a capture-anomaly refund (Admin only)",
)
def dispatch_admin_payment_refund(
    refund_id: uuid.UUID,
    payload: AdminRefundDispatchRequest,
    request: Request,
    admin_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    provider: PaymentProvider = Depends(get_payment_provider),
    settings: Settings = Depends(get_settings),
) -> AdminPaymentRefundOut:
    refund = payment_service.dispatch_pending_refund(
        db,
        refund_id=refund_id,
        provider=provider,
        settings=settings,
        actor_user_id=admin_user.id,
        confirm_anomaly_refund=payload.confirm_anomaly_refund,
        ip_address=request.client.host if request.client else None,
    )
    order_number = db.scalar(
        select(Order.order_number).where(Order.id == refund.order_id)
    )
    return payment_service.to_admin_payment_refund_out(
        refund, order_number=order_number
    )


# --- Admin Dashboard Metrics, Orders & Audit Logs ---


@router.get(
    "/metrics",
    response_model=AdminMarketplaceMetricsOut,
    summary="Real PostgreSQL marketplace operational and financial metrics (Admin only)",
)
def get_admin_metrics(db: Session = Depends(get_db)) -> AdminMarketplaceMetricsOut:
    rec = finance_service.get_financial_reconciliation_report(db, currency="INR")
    return AdminMarketplaceMetricsOut(
        users_total=int(db.scalar(select(func.count(User.id))) or 0),
        customers_total=int(
            db.scalar(
                select(func.count(User.id)).where(User.role == PlatformRole.CUSTOMER)
            )
            or 0
        ),
        suppliers_total=int(
            db.scalar(
                select(func.count(User.id)).where(User.role == PlatformRole.SUPPLIER)
            )
            or 0
        ),
        approved_suppliers=int(
            db.scalar(
                select(func.count(SupplierProfile.id)).where(
                    SupplierProfile.verification_status
                    == SupplierVerificationStatus.APPROVED
                )
            )
            or 0
        ),
        pending_suppliers=int(
            db.scalar(
                select(func.count(SupplierProfile.id)).where(
                    SupplierProfile.verification_status == SupplierVerificationStatus.PENDING,
                    SupplierProfile.submitted_at.is_not(None),
                )
            )
            or 0
        ),
        approved_b2b_buyers=int(
            db.scalar(
                select(func.count(BusinessAccount.id)).where(
                    BusinessAccount.account_type == BusinessType.B2B_BUYER,
                    BusinessAccount.onboarding_status == OnboardingStatus.APPROVED,
                )
            )
            or 0
        ),
        pending_b2b_buyers=int(
            db.scalar(
                select(func.count(BusinessAccount.id)).where(
                    BusinessAccount.account_type == BusinessType.B2B_BUYER,
                    BusinessAccount.onboarding_status.in_(
                        [OnboardingStatus.SUBMITTED, OnboardingStatus.UNDER_REVIEW]
                    ),
                )
            )
            or 0
        ),
        published_diamonds=int(
            db.scalar(
                select(func.count(Diamond.id)).where(
                    Diamond.listing_status == DiamondListingStatus.PUBLISHED
                )
            )
            or 0
        ),
        pending_diamond_reviews=int(
            db.scalar(
                select(func.count(Diamond.id)).where(
                    Diamond.listing_status == DiamondListingStatus.PENDING
                )
            )
            or 0
        ),
        enquiries_total=int(db.scalar(select(func.count(DiamondEnquiry.id))) or 0),
        orders_total=int(db.scalar(select(func.count(Order.id))) or 0),
        confirmed_or_fulfilled_orders=int(
            db.scalar(
                select(func.count(Order.id)).where(
                    Order.order_status.in_(
                        [
                            OrderStatus.CONFIRMED,
                            OrderStatus.PARTIALLY_FULFILLED,
                            OrderStatus.FULFILLED,
                            OrderStatus.COMPLETED,
                        ]
                    )
                )
            )
            or 0
        ),
        requires_refund_orders=int(
            db.scalar(
                select(func.count(Order.id)).where(
                    Order.order_status == OrderStatus.REQUIRES_REFUND
                )
            )
            or 0
        ),
        pending_refunds_or_anomalies=int(
            db.scalar(
                select(func.count(PaymentRefund.id)).where(
                    PaymentRefund.status.in_(
                        [
                            PaymentRefundStatus.PENDING,
                            PaymentRefundStatus.FAILED,
                            PaymentRefundStatus.REQUIRES_MANUAL_INTERVENTION,
                        ]
                    )
                )
            )
            or 0
        ),
        pending_settlements_count=int(
            db.scalar(
                select(func.count(finance_service.SettlementBatch.id)).where(
                    finance_service.SettlementBatch.status.in_(
                        [
                            SettlementStatus.PENDING_APPROVAL,
                            SettlementStatus.APPROVED,
                            SettlementStatus.FAILED,
                        ]
                    )
                )
            )
            or 0
        ),
        total_captured_gmv_inr=rec.total_captured_orders,
        total_commission_recognized_inr=rec.total_commission_recognized,
    )


@router.get(
    "/orders",
    response_model=OrderListResponse,
    summary="List platform orders for administrative oversight",
)
def list_admin_orders(
    order_status: OrderStatus | None = Query(default=None, alias="status"),
    payment_status: OrderPaymentStatus | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> OrderListResponse:
    return order_service.list_orders_for_admin(
        db,
        order_status=order_status,
        payment_status=payment_status,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/orders/{order_id}",
    response_model=OrderOut,
    summary="Inspect a specific platform order detail (Admin only)",
)
def get_admin_order_detail(
    order_id: uuid.UUID, db: Session = Depends(get_db)
) -> OrderOut:
    return order_service.get_order_detail_for_admin(db, order_id=order_id)


@router.get(
    "/audit-logs",
    response_model=AdminAuditLogListResponse,
    summary="Inspect immutable security and financial audit trail (Admin only)",
)
def list_admin_audit_logs(
    entity_type: str | None = Query(default=None, max_length=64),
    action: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> AdminAuditLogListResponse:
    filters = []
    if entity_type:
        filters.append(AuditLog.entity_type == entity_type.strip())
    if action:
        filters.append(AuditLog.action == action.strip())
    total = int(db.scalar(select(func.count(AuditLog.id)).where(*filters)) or 0)
    total_pages = max(1, math.ceil(total / page_size))
    rows = list(
        db.scalars(
            select(AuditLog)
            .where(*filters)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.asc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    return AdminAuditLogListResponse(
        items=[
            AdminAuditLogOut(
                id=r.id,
                actor_user_id=r.actor_user_id,
                action=r.action,
                entity_type=r.entity_type,
                entity_id=r.entity_id,
                details=r.details,
                ip_address=r.ip_address,
                created_at=r.created_at,
            )
            for r in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


# --- Stage 5.2.3 Finance: Commissions, Double-Entry Ledger & Settlements ---


@router.get(
    "/finance/commissions",
    response_model=list[CommissionConfigOut],
    summary="List platform default and supplier override commission configs (Admin only)",
)
def list_admin_commissions(
    active_only: bool = Query(default=True),
    db: Session = Depends(get_db),
) -> list[CommissionConfigOut]:
    return finance_service.list_commission_configs(db, active_only=active_only)


@router.post(
    "/finance/commissions",
    response_model=CommissionConfigOut,
    status_code=status.HTTP_201_CREATED,
    summary="Set active platform-default or supplier-specific commission rate without altering historical orders",
)
def upsert_admin_commission(
    payload: CommissionConfigUpsertRequest,
    request: Request,
    admin_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CommissionConfigOut:
    return finance_service.upsert_commission_config(
        db,
        admin_user=admin_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


@router.get(
    "/finance/commissions/report",
    response_model=list[CommissionReportRowOut],
    summary="Commission snapshot report across supplier sub-orders (Admin only)",
)
def get_admin_commission_report(
    supplier_profile_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[CommissionReportRowOut]:
    return finance_service.list_commission_report(
        db, supplier_profile_id=supplier_profile_id, limit=limit
    )


@router.get(
    "/finance/ledger/transactions",
    response_model=LedgerTransactionListResponse,
    summary="Inspect immutable double-entry ledger transactions and lines (Admin only)",
)
def list_admin_ledger_transactions(
    transaction_type: LedgerTransactionType | None = Query(default=None),
    order_id: uuid.UUID | None = Query(default=None),
    supplier_profile_id: uuid.UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> LedgerTransactionListResponse:
    return finance_service.list_ledger_transactions(
        db,
        transaction_type=transaction_type,
        order_id=order_id,
        supplier_profile_id=supplier_profile_id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/finance/reconciliation",
    response_model=FinancialReconciliationReportOut,
    summary="Run trial balance and financial reconciliation across ledger, payments, refunds, and settlements",
)
def get_admin_financial_reconciliation(
    currency: str = Query(default="INR", min_length=3, max_length=3),
    db: Session = Depends(get_db),
) -> FinancialReconciliationReportOut:
    return finance_service.get_financial_reconciliation_report(db, currency=currency)


@router.get(
    "/finance/suppliers/{supplier_profile_id}/earnings",
    response_model=finance_service.SupplierEarningsSummaryOut,
    summary="Inspect supplier payable balance and eligible settleable orders (Admin only)",
)
def get_admin_supplier_earnings(
    supplier_profile_id: uuid.UUID,
    currency: str = Query(default="INR", min_length=3, max_length=3),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    sp = db.get(SupplierProfile, supplier_profile_id)
    if sp is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Supplier profile not found."
        )
    return finance_service.get_supplier_earnings_summary(
        db, supplier_profile=sp, settings=settings, currency=currency
    )


@router.get(
    "/finance/settlements",
    response_model=SettlementBatchListResponse,
    summary="List supplier settlement batches (Admin only)",
)
def list_admin_settlements(
    supplier_profile_id: uuid.UUID | None = Query(default=None),
    status_filter: SettlementStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> SettlementBatchListResponse:
    return finance_service.list_settlement_batches(
        db,
        supplier_profile_id=supplier_profile_id,
        status_filter=status_filter,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/finance/settlements",
    response_model=SettlementBatchOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create an idempotent settlement payout batch for eligible delivered sub-orders (Admin only)",
)
def create_admin_settlement(
    payload: SettlementBatchCreateRequest,
    request: Request,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    admin_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JSONResponse:
    batch_out, created = finance_service.create_settlement_batch(
        db,
        admin_user=admin_user,
        payload=payload,
        raw_idempotency_key=idempotency_key,
        ip_address=request.client.host if request.client else None,
    )
    return JSONResponse(
        status_code=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        content=batch_out.model_dump(mode="json"),
    )


@router.post(
    "/finance/settlements/{batch_id}/approve",
    response_model=SettlementBatchOut,
    summary="Approve a pending supplier settlement batch (Admin only)",
)
def approve_admin_settlement(
    batch_id: uuid.UUID,
    request: Request,
    admin_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SettlementBatchOut:
    return finance_service.approve_settlement_batch(
        db,
        batch_id=batch_id,
        admin_user=admin_user,
        ip_address=request.client.host if request.client else None,
    )


@router.post(
    "/finance/settlements/{batch_id}/process",
    response_model=SettlementBatchOut,
    summary="Execute payout and post balanced ledger settlement entries for an approved batch (Admin only)",
)
def process_admin_settlement(
    batch_id: uuid.UUID,
    payload: SettlementProcessRequest,
    request: Request,
    admin_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SettlementBatchOut:
    return finance_service.process_settlement_batch(
        db,
        batch_id=batch_id,
        admin_user=admin_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


@router.post(
    "/finance/settlements/{batch_id}/cancel",
    response_model=SettlementBatchOut,
    summary="Cancel an unsettled supplier settlement batch (Admin only)",
)
def cancel_admin_settlement(
    batch_id: uuid.UUID,
    payload: SettlementCancelRequest,
    request: Request,
    admin_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SettlementBatchOut:
    return finance_service.cancel_settlement_batch(
        db,
        batch_id=batch_id,
        admin_user=admin_user,
        reason=payload.reason,
        ip_address=request.client.host if request.client else None,
    )


@router.get(
    "/notifications/emails",
    summary="Inspect audited email notification deliveries (Admin only)",
)
def list_admin_email_deliveries(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[dict]:
    from app.models.notification import EmailDeliveryLog

    rows = list(
        db.scalars(
            select(EmailDeliveryLog)
            .order_by(EmailDeliveryLog.created_at.desc())
            .limit(limit)
        ).all()
    )
    return [
        {
            "id": str(r.id),
            "recipient_email": r.recipient_email,
            "event_type": r.event_type,
            "subject": r.subject,
            "provider": r.provider,
            "status": r.status.value,
            "attempt_count": r.attempt_count,
            "error_message": r.error_message,
            "sent_at": r.sent_at.isoformat() if r.sent_at else None,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.post(
    "/notifications/emails/retry-failed",
    summary="Retry failed audited email deliveries through active EmailProvider (Admin only)",
)
def retry_failed_emails_endpoint(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    from app.services import notification_service

    retried = notification_service.retry_failed_email_deliveries(
        db, settings=settings
    )
    return {"retried": retried}
