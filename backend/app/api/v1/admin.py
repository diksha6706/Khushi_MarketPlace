"""Admin user management and business onboarding verification endpoints."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.payments import PaymentProvider, get_payment_provider
from app.core.storage import S3StorageService, get_storage_service
from app.models.business import BusinessAccount, OnboardingStatus
from app.models.diamond import DiamondListingStatus, DiamondOrigin
from app.models.enquiry import EnquiryStatus
from app.models.order import Order
from app.models.payment import PaymentRefundStatus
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
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
) -> AdminUserListResponse:
    """List users cleanly with deterministic pagination and without sensitive credentials."""
    return auth_service.list_users_for_admin(db, page=page, page_size=page_size)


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
