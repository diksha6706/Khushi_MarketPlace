"""Diamond enquiry and quotation workflow service with PostgreSQL row-locking."""

from datetime import UTC, datetime
from decimal import Decimal, ROUND_HALF_UP
import math
import uuid

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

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
from app.models.supplier import SupplierProfile, SupplierVerificationStatus
from app.models.user import PlatformRole, User
from app.schemas.business import AuditLogOut
from app.schemas.enquiry import (
    AdminEnquiryDetailOut,
    BuyerQuoteResponseRequest,
    DiamondEnquiryOut,
    EnquiryCloseRequest,
    EnquiryCreateRequest,
    EnquiryDetailOut,
    EnquiryDiamondSnapshotOut,
    EnquiryListResponse,
    QuotationCreateRequest,
    QuotationOut,
)
from app.core.config import get_settings
from app.services import notification_service
from app.services.audit_service import list_entity_audit_logs, record_audit_event
from app.services.supplier_service import require_approved_supplier_profile

MAX_TOTAL_PRICE = Decimal("999999999999.99")

TERMINAL_ENQUIRY_STATUSES = {
    EnquiryStatus.ACCEPTED,
    EnquiryStatus.CLOSED,
}

QUOTABLE_ENQUIRY_STATUSES = {
    EnquiryStatus.OPEN,
    EnquiryStatus.QUOTED,
    EnquiryStatus.DECLINED,
    EnquiryStatus.EXPIRED,
}


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _escape_like_term(raw: str) -> str:
    escaped = (
        raw.strip()
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    return f"%{escaped}%"


def _generate_enquiry_code() -> str:
    return f"ENQ-{uuid.uuid4().hex[:8].upper()}"


def _to_quotation_out(quotation: DiamondQuotation) -> QuotationOut:
    return QuotationOut.model_validate(quotation)


def _to_enquiry_out(
    enquiry: DiamondEnquiry,
    *,
    diamond: Diamond,
    supplier_profile: SupplierProfile,
    buyer_user: User,
    buyer_business: BusinessAccount | None,
) -> DiamondEnquiryOut:
    if buyer_business is not None:
        buyer_kind = "b2b_buyer"
        buyer_display_name = buyer_business.trade_name or buyer_business.legal_name
    else:
        buyer_kind = "collector"
        buyer_display_name = buyer_user.full_name

    sorted_quotes = sorted(
        enquiry.quotations,
        key=lambda q: q.version,
        reverse=True,
    )
    active_quote = next(
        (q for q in sorted_quotes if q.status == QuotationStatus.ACTIVE),
        None,
    )

    return DiamondEnquiryOut(
        id=enquiry.id,
        enquiry_code=enquiry.enquiry_code,
        diamond_id=enquiry.diamond_id,
        supplier_profile_id=enquiry.supplier_profile_id,
        supplier_display_name=supplier_profile.display_name,
        supplier_origin_hub=supplier_profile.origin_hub,
        buyer_kind=buyer_kind,
        buyer_display_name=buyer_display_name,
        buyer_business_id=enquiry.buyer_business_id,
        enquiry_type=enquiry.enquiry_type,
        requested_quantity=enquiry.requested_quantity,
        subject=enquiry.subject,
        buyer_notes=enquiry.buyer_notes,
        target_price_per_carat=enquiry.target_price_per_carat,
        status=enquiry.status,
        closed_reason=enquiry.closed_reason,
        accepted_at=enquiry.accepted_at,
        declined_at=enquiry.declined_at,
        closed_at=enquiry.closed_at,
        created_at=enquiry.created_at,
        updated_at=enquiry.updated_at,
        active_quotation=_to_quotation_out(active_quote) if active_quote else None,
        diamond=EnquiryDiamondSnapshotOut(
            id=diamond.id,
            sku=diamond.sku,
            title=diamond.title,
            origin_type=diamond.origin_type,
            shape=diamond.shape,
            carat=diamond.carat,
            color=diamond.color,
            clarity=diamond.clarity,
            currency=diamond.currency,
            price_per_carat=diamond.price_per_carat,
            total_price=diamond.total_price,
            quantity_available=max(
                0, diamond.quantity_available - diamond.quantity_reserved
            ),
            is_available=bool(
                diamond.is_available
                and (diamond.quantity_available - diamond.quantity_reserved) > 0
            ),
            listing_status=diamond.listing_status,
        ),
    )


def _require_customer_role(user: User) -> None:
    if user.role != PlatformRole.CUSTOMER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only customer or B2B buyer accounts can perform buyer enquiry actions.",
        )


def _validate_b2b_buyer_access(
    db: Session,
    *,
    user: User,
    business_id: uuid.UUID,
) -> BusinessAccount:
    """Independently derive and validate B2B buyer business type, approval, active flag, and membership."""
    business = db.get(BusinessAccount, business_id)
    if business is None or not business.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Buyer business account not found.",
        )

    if business.account_type != BusinessType.B2B_BUYER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Selected business is not a B2B buyer account.",
        )

    membership = db.scalar(
        select(BusinessMembership).where(
            BusinessMembership.business_account_id == business.id,
            BusinessMembership.user_id == user.id,
            BusinessMembership.status == MembershipStatus.ACTIVE,
            BusinessMembership.member_role.in_(
                [
                    BusinessMembershipRole.OWNER,
                    BusinessMembershipRole.MANAGER,
                    BusinessMembershipRole.BUYER,
                ]
            ),
        )
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have an active membership in this B2B buyer business account.",
        )

    if business.onboarding_status != OnboardingStatus.APPROVED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Business onboarding must be approved before managing B2B enquiries.",
        )

    return business


def _verify_buyer_enquiry_access(
    db: Session,
    *,
    enquiry: DiamondEnquiry,
    user: User,
) -> BusinessAccount | None:
    _require_customer_role(user)
    if enquiry.buyer_business_id is not None:
        return _validate_b2b_buyer_access(
            db, user=user, business_id=enquiry.buyer_business_id
        )
    if enquiry.buyer_user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this enquiry.",
        )
    return None


def _reconcile_lazy_expiry_on_enquiry(
    db: Session,
    *,
    enquiry: DiamondEnquiry,
    actor_user_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    commit: bool = True,
) -> bool:
    """Expire stale active quotation & enquiry durably if valid_until has elapsed."""
    if enquiry.status != EnquiryStatus.QUOTED:
        return False

    now = datetime.now(UTC)
    active_quote = next(
        (q for q in enquiry.quotations if q.status == QuotationStatus.ACTIVE),
        None,
    )
    if active_quote is None or _ensure_utc(active_quote.valid_until) > now:
        return False

    locked_enquiry = db.scalar(
        select(DiamondEnquiry)
        .where(DiamondEnquiry.id == enquiry.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    locked_quote = db.scalar(
        select(DiamondQuotation)
        .where(DiamondQuotation.id == active_quote.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        locked_enquiry is None
        or locked_quote is None
        or locked_enquiry.status != EnquiryStatus.QUOTED
        or locked_quote.status != QuotationStatus.ACTIVE
        or _ensure_utc(locked_quote.valid_until) > now
    ):
        return False

    locked_quote.status = QuotationStatus.EXPIRED
    locked_enquiry.status = EnquiryStatus.EXPIRED
    record_audit_event(
        db,
        actor_user_id=actor_user_id,
        action="enquiry_quotation_expired",
        entity_type="diamond_enquiry",
        entity_id=locked_enquiry.id,
        details={
            "enquiry_code": locked_enquiry.enquiry_code,
            "quotation_id": str(locked_quote.id),
            "version": locked_quote.version,
            "valid_until": _ensure_utc(locked_quote.valid_until).isoformat(),
        },
        ip_address=ip_address,
    )
    if commit:
        db.commit()
    else:
        db.flush()
    return True


def _load_enquiry_bundle(
    db: Session,
    *,
    enquiry_id: uuid.UUID,
) -> tuple[
    DiamondEnquiry,
    Diamond,
    SupplierProfile,
    BusinessAccount,
    User,
    BusinessAccount | None,
]:
    row = db.execute(
        select(
            DiamondEnquiry,
            Diamond,
            SupplierProfile,
            BusinessAccount,
            User,
        )
        .join(Diamond, Diamond.id == DiamondEnquiry.diamond_id)
        .join(SupplierProfile, SupplierProfile.id == DiamondEnquiry.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .join(User, User.id == DiamondEnquiry.buyer_user_id)
        .options(selectinload(DiamondEnquiry.quotations))
        .where(DiamondEnquiry.id == enquiry_id)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond enquiry not found.",
        )

    enquiry, diamond, supplier_profile, supplier_business, buyer_user = row
    buyer_business = (
        db.get(BusinessAccount, enquiry.buyer_business_id)
        if enquiry.buyer_business_id is not None
        else None
    )
    return (
        enquiry,
        diamond,
        supplier_profile,
        supplier_business,
        buyer_user,
        buyer_business,
    )


def _assert_diamond_eligible_for_trade(
    *,
    diamond: Diamond,
    supplier_profile: SupplierProfile,
    supplier_business: BusinessAccount,
    requested_quantity: int,
    missing_as_404: bool = False,
) -> None:
    """Verify published/available/non-demo/approved-supplier/active-business and sufficient stock."""
    listing_ok = (
        diamond.listing_status == DiamondListingStatus.PUBLISHED
        and diamond.is_available
        and not diamond.is_demo
        and supplier_profile.verification_status == SupplierVerificationStatus.APPROVED
        and supplier_business.is_active
    )
    if not listing_ok:
        if missing_as_404:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Diamond listing not found or unavailable.",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Diamond listing is no longer published, available, or backed by an active approved supplier.",
        )

    sellable_quantity = diamond.quantity_available - diamond.quantity_reserved
    if sellable_quantity < requested_quantity:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Requested quantity ({requested_quantity}) exceeds currently "
                f"available unreserved inventory ({max(0, sellable_quantity)})."
            ),
        )


def _paginate_enquiry_rows(
    db: Session,
    *,
    base_stmt,
    count_stmt,
    page: int,
    page_size: int,
) -> EnquiryListResponse:
    total = int(db.scalar(count_stmt) or 0)
    total_pages = max(1, math.ceil(total / page_size))

    rows = db.execute(
        base_stmt.order_by(DiamondEnquiry.updated_at.desc(), DiamondEnquiry.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    any_expired = False
    for enquiry, _, _, _, _ in rows:
        if _reconcile_lazy_expiry_on_enquiry(db, enquiry=enquiry):
            any_expired = True

    if any_expired:
        rows = db.execute(
            base_stmt.order_by(
                DiamondEnquiry.updated_at.desc(), DiamondEnquiry.created_at.desc()
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()

    buyer_biz_ids = {
        e.buyer_business_id for e, _, _, _, _ in rows if e.buyer_business_id is not None
    }
    buyer_biz_map = {}
    if buyer_biz_ids:
        for b in db.scalars(
            select(BusinessAccount).where(BusinessAccount.id.in_(buyer_biz_ids))
        ).all():
            buyer_biz_map[b.id] = b

    items = [
        _to_enquiry_out(
            enquiry,
            diamond=diamond,
            supplier_profile=supplier_profile,
            buyer_user=buyer_user,
            buyer_business=(
                buyer_biz_map.get(enquiry.buyer_business_id)
                if enquiry.buyer_business_id is not None
                else None
            ),
        )
        for enquiry, diamond, supplier_profile, _, buyer_user in rows
    ]
    return EnquiryListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def create_buyer_enquiry(
    db: Session,
    *,
    buyer_user: User,
    payload: EnquiryCreateRequest,
    ip_address: str | None = None,
) -> EnquiryDetailOut:
    """Create an enquiry for a published non-demo diamond (personal or approved B2B buyer)."""
    _require_customer_role(buyer_user)

    buyer_business: BusinessAccount | None = None
    if payload.buyer_business_id is not None:
        buyer_business = _validate_b2b_buyer_access(
            db, user=buyer_user, business_id=payload.buyer_business_id
        )

    row = db.execute(
        select(Diamond, SupplierProfile, BusinessAccount)
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .where(Diamond.id == payload.diamond_id)
        .with_for_update(of=Diamond)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond listing not found or unavailable.",
        )
    diamond, supplier_profile, supplier_business = row

    # Reconcile any elapsed quoted enquiry strictly within the SAME transaction
    # (commit=False -> flush only) so the Diamond lock is never dropped early.
    existing_quoted = db.scalars(
        select(DiamondEnquiry)
        .options(selectinload(DiamondEnquiry.quotations))
        .where(
            DiamondEnquiry.diamond_id == diamond.id,
            DiamondEnquiry.status == EnquiryStatus.QUOTED,
            (
                DiamondEnquiry.buyer_business_id == buyer_business.id
                if buyer_business is not None
                else and_(
                    DiamondEnquiry.buyer_business_id.is_(None),
                    DiamondEnquiry.buyer_user_id == buyer_user.id,
                )
            ),
        )
    ).all()
    for eq in existing_quoted:
        _reconcile_lazy_expiry_on_enquiry(
            db,
            enquiry=eq,
            actor_user_id=buyer_user.id,
            ip_address=ip_address,
            commit=False,
        )

    _assert_diamond_eligible_for_trade(
        diamond=diamond,
        supplier_profile=supplier_profile,
        supplier_business=supplier_business,
        requested_quantity=payload.requested_quantity,
        missing_as_404=True,
    )

    enquiry = DiamondEnquiry(
        enquiry_code=_generate_enquiry_code(),
        diamond_id=diamond.id,
        supplier_profile_id=supplier_profile.id,
        buyer_user_id=buyer_user.id,
        buyer_business_id=buyer_business.id if buyer_business else None,
        enquiry_type=payload.enquiry_type,
        requested_quantity=payload.requested_quantity,
        subject=payload.subject,
        buyer_notes=payload.buyer_notes,
        target_price_per_carat=payload.target_price_per_carat,
        status=EnquiryStatus.OPEN,
    )
    db.add(enquiry)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active enquiry already exists for this diamond.",
        ) from exc

    record_audit_event(
        db,
        actor_user_id=buyer_user.id,
        action="enquiry_created",
        entity_type="diamond_enquiry",
        entity_id=enquiry.id,
        details={
            "enquiry_code": enquiry.enquiry_code,
            "diamond_id": str(diamond.id),
            "sku": diamond.sku,
            "enquiry_type": enquiry.enquiry_type.value,
            "requested_quantity": enquiry.requested_quantity,
            "buyer_kind": "b2b_buyer" if buyer_business else "collector",
            "buyer_business_id": str(buyer_business.id) if buyer_business else None,
        },
        ip_address=ip_address,
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active enquiry already exists for this diamond.",
        ) from exc

    notification_service.notify_supplier_team(
        db,
        supplier_profile_id=diamond.supplier_profile_id,
        event_type="enquiry_received",
        title=f"New Enquiry {enquiry.enquiry_code}",
        message=f"A buyer requested a quote on SKU {diamond.sku} (qty {enquiry.requested_quantity}).",
        idempotency_key_prefix=f"enq_recv:{enquiry.id}",
        settings=get_settings(),
        entity_type="diamond_enquiry",
        entity_id=enquiry.id,
        action_url="/supplier/enquiries",
    )
    db.commit()

    return get_buyer_enquiry_detail(
        db, enquiry_id=enquiry.id, buyer_user=buyer_user
    )


def list_buyer_enquiries(
    db: Session,
    *,
    buyer_user: User,
    status_filter: EnquiryStatus | None = None,
    buyer_business_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> EnquiryListResponse:
    _require_customer_role(buyer_user)

    if buyer_business_id is not None:
        _validate_b2b_buyer_access(
            db, user=buyer_user, business_id=buyer_business_id
        )
        ownership_filter = DiamondEnquiry.buyer_business_id == buyer_business_id
    else:
        active_b2b_ids = list(
            db.scalars(
                select(BusinessMembership.business_account_id)
                .join(
                    BusinessAccount,
                    BusinessAccount.id == BusinessMembership.business_account_id,
                )
                .where(
                    BusinessMembership.user_id == buyer_user.id,
                    BusinessMembership.status == MembershipStatus.ACTIVE,
                    BusinessAccount.is_active.is_(True),
                    BusinessAccount.account_type == BusinessType.B2B_BUYER,
                    BusinessAccount.onboarding_status == OnboardingStatus.APPROVED,
                )
            ).all()
        )
        personal_cond = and_(
            DiamondEnquiry.buyer_business_id.is_(None),
            DiamondEnquiry.buyer_user_id == buyer_user.id,
        )
        ownership_filter = (
            or_(personal_cond, DiamondEnquiry.buyer_business_id.in_(active_b2b_ids))
            if active_b2b_ids
            else personal_cond
        )

    filters = [ownership_filter]
    if status_filter is not None:
        filters.append(DiamondEnquiry.status == status_filter)

    base_stmt = (
        select(
            DiamondEnquiry,
            Diamond,
            SupplierProfile,
            BusinessAccount,
            User,
        )
        .join(Diamond, Diamond.id == DiamondEnquiry.diamond_id)
        .join(SupplierProfile, SupplierProfile.id == DiamondEnquiry.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .join(User, User.id == DiamondEnquiry.buyer_user_id)
        .options(selectinload(DiamondEnquiry.quotations))
        .where(*filters)
    )
    count_stmt = select(func.count(DiamondEnquiry.id)).where(*filters)

    return _paginate_enquiry_rows(
        db,
        base_stmt=base_stmt,
        count_stmt=count_stmt,
        page=page,
        page_size=page_size,
    )


def get_buyer_enquiry_detail(
    db: Session,
    *,
    enquiry_id: uuid.UUID,
    buyer_user: User,
) -> EnquiryDetailOut:
    enquiry, diamond, supplier_profile, _, orig_buyer_user, buyer_business = (
        _load_enquiry_bundle(db, enquiry_id=enquiry_id)
    )
    _verify_buyer_enquiry_access(db, enquiry=enquiry, user=buyer_user)

    if _reconcile_lazy_expiry_on_enquiry(
        db, enquiry=enquiry, actor_user_id=buyer_user.id
    ):
        enquiry, diamond, supplier_profile, _, orig_buyer_user, buyer_business = (
            _load_enquiry_bundle(db, enquiry_id=enquiry_id)
        )

    sorted_quotes = sorted(enquiry.quotations, key=lambda q: q.version, reverse=True)
    return EnquiryDetailOut(
        enquiry=_to_enquiry_out(
            enquiry,
            diamond=diamond,
            supplier_profile=supplier_profile,
            buyer_user=orig_buyer_user,
            buyer_business=buyer_business,
        ),
        quotations=[_to_quotation_out(q) for q in sorted_quotes],
    )


def respond_to_quotation(
    db: Session,
    *,
    enquiry_id: uuid.UUID,
    buyer_user: User,
    payload: BuyerQuoteResponseRequest,
    ip_address: str | None = None,
) -> EnquiryDetailOut:
    """Buyer accepts or declines the active quotation inside canonical Diamond->Enquiry->Quote lock order."""
    _require_customer_role(buyer_user)

    target_diamond_id = db.scalar(
        select(DiamondEnquiry.diamond_id).where(DiamondEnquiry.id == enquiry_id)
    )
    if target_diamond_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond enquiry not found.",
        )

    # Canonical lock #1: Diamond
    diamond_row = db.execute(
        select(Diamond, SupplierProfile, BusinessAccount)
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .where(Diamond.id == target_diamond_id)
        .with_for_update(of=Diamond)
        .execution_options(populate_existing=True)
    ).first()

    # Canonical lock #2: DiamondEnquiry
    locked_enquiry = db.scalar(
        select(DiamondEnquiry)
        .where(DiamondEnquiry.id == enquiry_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_enquiry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond enquiry not found.",
        )

    _verify_buyer_enquiry_access(db, enquiry=locked_enquiry, user=buyer_user)

    if locked_enquiry.status != EnquiryStatus.QUOTED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Enquiry cannot be responded to while in '{locked_enquiry.status.value}' status.",
        )

    # Canonical lock #3: DiamondQuotation
    active_quote = db.scalar(
        select(DiamondQuotation)
        .where(
            DiamondQuotation.enquiry_id == locked_enquiry.id,
            DiamondQuotation.status == QuotationStatus.ACTIVE,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if active_quote is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No active quotation found for this enquiry.",
        )

    now = datetime.now(UTC)
    if _ensure_utc(active_quote.valid_until) <= now:
        active_quote.status = QuotationStatus.EXPIRED
        locked_enquiry.status = EnquiryStatus.EXPIRED
        record_audit_event(
            db,
            actor_user_id=buyer_user.id,
            action="enquiry_quotation_expired",
            entity_type="diamond_enquiry",
            entity_id=locked_enquiry.id,
            details={
                "enquiry_code": locked_enquiry.enquiry_code,
                "quotation_id": str(active_quote.id),
                "version": active_quote.version,
                "valid_until": _ensure_utc(active_quote.valid_until).isoformat(),
            },
            ip_address=ip_address,
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This quotation has expired and can no longer be accepted or declined.",
        )

    if payload.decision == "accepted":
        if diamond_row is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Referenced diamond listing is unavailable.",
            )
        diamond, supplier_profile, supplier_business = diamond_row
        _assert_diamond_eligible_for_trade(
            diamond=diamond,
            supplier_profile=supplier_profile,
            supplier_business=supplier_business,
            requested_quantity=locked_enquiry.requested_quantity,
            missing_as_404=False,
        )

        active_quote.status = QuotationStatus.ACCEPTED
        locked_enquiry.status = EnquiryStatus.ACCEPTED
        locked_enquiry.accepted_at = now
        action_name = "enquiry_quotation_accepted"
        audit_details = {
            "enquiry_code": locked_enquiry.enquiry_code,
            "quotation_id": str(active_quote.id),
            "version": active_quote.version,
            "quoted_total_price": str(active_quote.quoted_total_price),
            "currency": active_quote.currency,
            "buyer_business_id": (
                str(locked_enquiry.buyer_business_id)
                if locked_enquiry.buyer_business_id
                else None
            ),
        }
    else:
        active_quote.status = QuotationStatus.DECLINED
        locked_enquiry.status = EnquiryStatus.DECLINED
        locked_enquiry.declined_at = now
        action_name = "enquiry_quotation_declined"
        audit_details = {
            "enquiry_code": locked_enquiry.enquiry_code,
            "quotation_id": str(active_quote.id),
            "version": active_quote.version,
            "has_response_notes": bool(payload.response_notes),
        }

    active_quote.responded_by_user_id = buyer_user.id
    active_quote.buyer_response_notes = payload.response_notes
    active_quote.responded_at = now

    record_audit_event(
        db,
        actor_user_id=buyer_user.id,
        action=action_name,
        entity_type="diamond_enquiry",
        entity_id=locked_enquiry.id,
        details=audit_details,
        ip_address=ip_address,
    )
    db.commit()

    return get_buyer_enquiry_detail(
        db, enquiry_id=locked_enquiry.id, buyer_user=buyer_user
    )


def close_enquiry_by_buyer(
    db: Session,
    *,
    enquiry_id: uuid.UUID,
    buyer_user: User,
    payload: EnquiryCloseRequest,
    ip_address: str | None = None,
) -> EnquiryDetailOut:
    _require_customer_role(buyer_user)

    locked_enquiry = db.scalar(
        select(DiamondEnquiry)
        .where(DiamondEnquiry.id == enquiry_id)
        .with_for_update()
    )
    if locked_enquiry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond enquiry not found.",
        )

    _verify_buyer_enquiry_access(db, enquiry=locked_enquiry, user=buyer_user)

    if locked_enquiry.status in TERMINAL_ENQUIRY_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot close enquiry in terminal '{locked_enquiry.status.value}' status.",
        )

    previous_status = locked_enquiry.status.value
    cancelled_quote_id = None
    active_quote = db.scalar(
        select(DiamondQuotation)
        .where(
            DiamondQuotation.enquiry_id == locked_enquiry.id,
            DiamondQuotation.status == QuotationStatus.ACTIVE,
        )
        .with_for_update()
    )
    if active_quote is not None:
        active_quote.status = QuotationStatus.CANCELLED
        cancelled_quote_id = str(active_quote.id)

    now = datetime.now(UTC)
    locked_enquiry.status = EnquiryStatus.CLOSED
    locked_enquiry.closed_by_user_id = buyer_user.id
    locked_enquiry.closed_reason = payload.reason
    locked_enquiry.closed_at = now

    record_audit_event(
        db,
        actor_user_id=buyer_user.id,
        action="enquiry_closed_by_buyer",
        entity_type="diamond_enquiry",
        entity_id=locked_enquiry.id,
        details={
            "enquiry_code": locked_enquiry.enquiry_code,
            "previous_status": previous_status,
            "cancelled_quotation_id": cancelled_quote_id,
            "reason": payload.reason,
        },
        ip_address=ip_address,
    )
    db.commit()

    return get_buyer_enquiry_detail(
        db, enquiry_id=locked_enquiry.id, buyer_user=buyer_user
    )


# --- Supplier Enquiry & Quotation Management ---


def list_supplier_enquiries(
    db: Session,
    *,
    business: BusinessAccount,
    status_filter: EnquiryStatus | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> EnquiryListResponse:
    profile = require_approved_supplier_profile(db, business=business)

    filters = [DiamondEnquiry.supplier_profile_id == profile.id]
    if status_filter is not None:
        filters.append(DiamondEnquiry.status == status_filter)
    if q and q.strip():
        term = _escape_like_term(q)
        filters.append(
            or_(
                DiamondEnquiry.enquiry_code.ilike(term, escape="\\"),
                DiamondEnquiry.subject.ilike(term, escape="\\"),
                Diamond.sku.ilike(term, escape="\\"),
                Diamond.title.ilike(term, escape="\\"),
            )
        )

    base_stmt = (
        select(
            DiamondEnquiry,
            Diamond,
            SupplierProfile,
            BusinessAccount,
            User,
        )
        .join(Diamond, Diamond.id == DiamondEnquiry.diamond_id)
        .join(SupplierProfile, SupplierProfile.id == DiamondEnquiry.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .join(User, User.id == DiamondEnquiry.buyer_user_id)
        .options(selectinload(DiamondEnquiry.quotations))
        .where(*filters)
    )
    count_stmt = (
        select(func.count(DiamondEnquiry.id))
        .join(Diamond, Diamond.id == DiamondEnquiry.diamond_id)
        .where(*filters)
    )

    return _paginate_enquiry_rows(
        db,
        base_stmt=base_stmt,
        count_stmt=count_stmt,
        page=page,
        page_size=page_size,
    )


def get_supplier_enquiry_detail(
    db: Session,
    *,
    business: BusinessAccount,
    enquiry_id: uuid.UUID,
) -> EnquiryDetailOut:
    profile = require_approved_supplier_profile(db, business=business)
    enquiry, diamond, supplier_profile, _, buyer_user, buyer_business = (
        _load_enquiry_bundle(db, enquiry_id=enquiry_id)
    )
    if enquiry.supplier_profile_id != profile.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond enquiry not found.",
        )

    if _reconcile_lazy_expiry_on_enquiry(db, enquiry=enquiry):
        enquiry, diamond, supplier_profile, _, buyer_user, buyer_business = (
            _load_enquiry_bundle(db, enquiry_id=enquiry_id)
        )

    sorted_quotes = sorted(enquiry.quotations, key=lambda q: q.version, reverse=True)
    return EnquiryDetailOut(
        enquiry=_to_enquiry_out(
            enquiry,
            diamond=diamond,
            supplier_profile=supplier_profile,
            buyer_user=buyer_user,
            buyer_business=buyer_business,
        ),
        quotations=[_to_quotation_out(q) for q in sorted_quotes],
    )


def create_or_revise_quotation(
    db: Session,
    *,
    business: BusinessAccount,
    enquiry_id: uuid.UUID,
    actor: User,
    payload: QuotationCreateRequest,
    ip_address: str | None = None,
) -> EnquiryDetailOut:
    """Issue or revise a supplier quotation following canonical Diamond->Enquiry->Quote lock order."""
    profile = require_approved_supplier_profile(db, business=business)

    target_diamond_id = db.scalar(
        select(DiamondEnquiry.diamond_id).where(DiamondEnquiry.id == enquiry_id)
    )
    if target_diamond_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond enquiry not found.",
        )

    # Canonical lock #1: Diamond
    row = db.execute(
        select(Diamond, SupplierProfile, BusinessAccount)
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .where(Diamond.id == target_diamond_id)
        .with_for_update(of=Diamond)
        .execution_options(populate_existing=True)
    ).first()

    # Canonical lock #2: DiamondEnquiry
    locked_enquiry = db.scalar(
        select(DiamondEnquiry)
        .where(DiamondEnquiry.id == enquiry_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_enquiry is None or locked_enquiry.supplier_profile_id != profile.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond enquiry not found.",
        )

    if locked_enquiry.status not in QUOTABLE_ENQUIRY_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot issue a quotation while enquiry is '{locked_enquiry.status.value}'.",
        )

    # Mandatory validation inside locked transaction: published, available, non-demo,
    # approved & active supplier, and sellable quantity >= requested_quantity.
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Referenced diamond listing is unavailable.",
        )
    diamond, supplier_profile, supplier_business = row
    _assert_diamond_eligible_for_trade(
        diamond=diamond,
        supplier_profile=supplier_profile,
        supplier_business=supplier_business,
        requested_quantity=locked_enquiry.requested_quantity,
        missing_as_404=False,
    )

    if payload.currency != diamond.currency:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Quotation currency must match listing currency ({diamond.currency}).",
        )

    quoted_total = (
        diamond.carat
        * payload.quoted_price_per_carat
        * Decimal(locked_enquiry.requested_quantity)
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    if quoted_total > MAX_TOTAL_PRICE or quoted_total <= Decimal("0"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Computed quotation total exceeds supported precision.",
        )

    existing_quotes = list(
        db.scalars(
            select(DiamondQuotation)
            .where(DiamondQuotation.enquiry_id == locked_enquiry.id)
            .order_by(DiamondQuotation.version.desc())
            .with_for_update()
        ).all()
    )
    superseded_id: str | None = None
    for q_row in existing_quotes:
        if q_row.status == QuotationStatus.ACTIVE:
            q_row.status = QuotationStatus.SUPERSEDED
            superseded_id = str(q_row.id)

    db.flush()

    next_version = (existing_quotes[0].version if existing_quotes else 0) + 1
    new_quote = DiamondQuotation(
        enquiry_id=locked_enquiry.id,
        supplier_user_id=actor.id,
        version=next_version,
        currency=payload.currency,
        quoted_price_per_carat=payload.quoted_price_per_carat,
        quoted_total_price=quoted_total,
        valid_until=payload.valid_until,
        payment_terms=payload.payment_terms,
        delivery_timeline=payload.delivery_timeline,
        supplier_notes=payload.supplier_notes,
        status=QuotationStatus.ACTIVE,
    )
    db.add(new_quote)
    db.flush()

    locked_enquiry.status = EnquiryStatus.QUOTED

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="enquiry_quoted",
        entity_type="diamond_enquiry",
        entity_id=locked_enquiry.id,
        details={
            "enquiry_code": locked_enquiry.enquiry_code,
            "quotation_id": str(new_quote.id),
            "version": new_quote.version,
            "quoted_price_per_carat": str(new_quote.quoted_price_per_carat),
            "quoted_total_price": str(new_quote.quoted_total_price),
            "currency": new_quote.currency,
            "valid_until": new_quote.valid_until.isoformat(),
            "superseded_quotation_id": superseded_id,
        },
        ip_address=ip_address,
    )
    db.commit()
    notification_service.emit_notification_and_email(
        db,
        user_id=locked_enquiry.buyer_user_id,
        event_type="quotation_updated",
        title=f"Quotation Issued on {locked_enquiry.enquiry_code}",
        message=f"Supplier issued quotation v{new_quote.version} totaling {new_quote.quoted_total_price} {new_quote.currency}.",
        idempotency_key=f"quote_new:{new_quote.id}",
        settings=get_settings(),
        entity_type="diamond_enquiry",
        entity_id=locked_enquiry.id,
        action_url=f"/account/enquiries?enquiryId={locked_enquiry.id}",
    )
    db.commit()

    return get_supplier_enquiry_detail(
        db, business=business, enquiry_id=locked_enquiry.id
    )


def close_enquiry_by_supplier(
    db: Session,
    *,
    business: BusinessAccount,
    enquiry_id: uuid.UUID,
    actor: User,
    payload: EnquiryCloseRequest,
    ip_address: str | None = None,
) -> EnquiryDetailOut:
    profile = require_approved_supplier_profile(db, business=business)

    locked_enquiry = db.scalar(
        select(DiamondEnquiry)
        .where(DiamondEnquiry.id == enquiry_id)
        .with_for_update()
    )
    if locked_enquiry is None or locked_enquiry.supplier_profile_id != profile.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond enquiry not found.",
        )

    if locked_enquiry.status in TERMINAL_ENQUIRY_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot close enquiry in terminal '{locked_enquiry.status.value}' status.",
        )

    previous_status = locked_enquiry.status.value
    cancelled_quote_id = None
    active_quote = db.scalar(
        select(DiamondQuotation)
        .where(
            DiamondQuotation.enquiry_id == locked_enquiry.id,
            DiamondQuotation.status == QuotationStatus.ACTIVE,
        )
        .with_for_update()
    )
    if active_quote is not None:
        active_quote.status = QuotationStatus.CANCELLED
        cancelled_quote_id = str(active_quote.id)

    now = datetime.now(UTC)
    locked_enquiry.status = EnquiryStatus.CLOSED
    locked_enquiry.closed_by_user_id = actor.id
    locked_enquiry.closed_reason = payload.reason
    locked_enquiry.closed_at = now

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="enquiry_closed_by_supplier",
        entity_type="diamond_enquiry",
        entity_id=locked_enquiry.id,
        details={
            "enquiry_code": locked_enquiry.enquiry_code,
            "previous_status": previous_status,
            "cancelled_quotation_id": cancelled_quote_id,
            "reason": payload.reason,
        },
        ip_address=ip_address,
    )
    db.commit()

    return get_supplier_enquiry_detail(
        db, business=business, enquiry_id=locked_enquiry.id
    )


# --- Admin Read-Only Oversight ---


def list_enquiries_for_admin(
    db: Session,
    *,
    status_filter: EnquiryStatus | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> EnquiryListResponse:
    filters = []
    if status_filter is not None:
        filters.append(DiamondEnquiry.status == status_filter)
    if q and q.strip():
        term = _escape_like_term(q)
        filters.append(
            or_(
                DiamondEnquiry.enquiry_code.ilike(term, escape="\\"),
                DiamondEnquiry.subject.ilike(term, escape="\\"),
                Diamond.sku.ilike(term, escape="\\"),
                Diamond.title.ilike(term, escape="\\"),
                SupplierProfile.display_name.ilike(term, escape="\\"),
            )
        )

    base_stmt = (
        select(
            DiamondEnquiry,
            Diamond,
            SupplierProfile,
            BusinessAccount,
            User,
        )
        .join(Diamond, Diamond.id == DiamondEnquiry.diamond_id)
        .join(SupplierProfile, SupplierProfile.id == DiamondEnquiry.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .join(User, User.id == DiamondEnquiry.buyer_user_id)
        .options(selectinload(DiamondEnquiry.quotations))
        .where(*filters)
    )
    count_stmt = (
        select(func.count(DiamondEnquiry.id))
        .join(Diamond, Diamond.id == DiamondEnquiry.diamond_id)
        .join(SupplierProfile, SupplierProfile.id == DiamondEnquiry.supplier_profile_id)
        .where(*filters)
    )

    return _paginate_enquiry_rows(
        db,
        base_stmt=base_stmt,
        count_stmt=count_stmt,
        page=page,
        page_size=page_size,
    )


def get_enquiry_admin_detail(
    db: Session, *, enquiry_id: uuid.UUID
) -> AdminEnquiryDetailOut:
    enquiry, diamond, supplier_profile, _, buyer_user, buyer_business = (
        _load_enquiry_bundle(db, enquiry_id=enquiry_id)
    )
    if _reconcile_lazy_expiry_on_enquiry(db, enquiry=enquiry):
        enquiry, diamond, supplier_profile, _, buyer_user, buyer_business = (
            _load_enquiry_bundle(db, enquiry_id=enquiry_id)
        )

    audit_entries = list_entity_audit_logs(
        db, entity_type="diamond_enquiry", entity_id=enquiry.id
    )
    actor_ids = {a.actor_user_id for a in audit_entries if a.actor_user_id is not None}
    actor_emails: dict[uuid.UUID, str] = {}
    if actor_ids:
        for uid, email in db.execute(
            select(User.id, User.email).where(User.id.in_(actor_ids))
        ).all():
            actor_emails[uid] = email

    sorted_quotes = sorted(enquiry.quotations, key=lambda q: q.version, reverse=True)
    return AdminEnquiryDetailOut(
        enquiry=_to_enquiry_out(
            enquiry,
            diamond=diamond,
            supplier_profile=supplier_profile,
            buyer_user=buyer_user,
            buyer_business=buyer_business,
        ),
        quotations=[_to_quotation_out(q) for q in sorted_quotes],
        audit_history=[
            AuditLogOut(
                id=a.id,
                actor_user_id=a.actor_user_id,
                actor_email=actor_emails.get(a.actor_user_id)
                if a.actor_user_id
                else None,
                action=a.action,
                entity_type=a.entity_type,
                entity_id=a.entity_id,
                details=a.details,
                created_at=a.created_at,
            )
            for a in audit_entries
        ],
    )
