"""Business account, onboarding workflow, membership, and admin review service."""

from datetime import UTC, datetime
import math
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
    BusinessType,
    MembershipStatus,
    OnboardingStatus,
)
from app.models.document import Document, DocumentReviewStatus
from app.models.user import PlatformRole, User, UserStatus
from app.schemas.business import (
    AdminBusinessListResponse,
    AdminBusinessReviewRequest,
    AuditLogOut,
    BusinessAccountOut,
    BusinessCreateRequest,
    BusinessMemberAddRequest,
    BusinessMemberOut,
    BusinessMemberUpdateRequest,
    BusinessOnboardingDetailOut,
    BusinessOnboardingUpdateRequest,
)
from app.schemas.document import DocumentOut
from app.services.audit_service import list_entity_audit_logs, record_audit_event
from app.services.auth_service import normalize_email

REQUIRED_ONBOARDING_FIELDS: list[tuple[str, str]] = [
    ("legal_name", "Legal business name"),
    ("registration_number", "Business registration number"),
    ("tax_id", "Tax ID / GSTIN"),
    ("contact_email", "Contact email"),
    ("contact_phone", "Contact phone"),
    ("address_line1", "Registered address line 1"),
    ("city", "City"),
    ("postal_code", "Postal code"),
    ("country", "Country"),
]


def _validate_user_compatible_with_business(
    user_role: PlatformRole,
    account_type: BusinessType,
) -> None:
    """Ensure platform role aligns with the business account type."""
    if user_role == PlatformRole.ADMIN:
        return
    if account_type == BusinessType.B2B_BUYER and user_role != PlatformRole.CUSTOMER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only customer accounts can belong to a B2B buyer business.",
        )
    if account_type == BusinessType.SUPPLIER and user_role != PlatformRole.SUPPLIER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only supplier accounts can belong to a supplier business.",
        )


def _to_business_out(
    business: BusinessAccount,
    *,
    my_role: BusinessMembershipRole | None = None,
    document_count: int | None = None,
) -> BusinessAccountOut:
    return BusinessAccountOut(
        id=business.id,
        account_type=business.account_type,
        legal_name=business.legal_name,
        trade_name=business.trade_name,
        registration_number=business.registration_number,
        tax_id=business.tax_id,
        country=business.country,
        default_currency=business.default_currency,
        contact_email=business.contact_email,
        contact_phone=business.contact_phone,
        website=business.website,
        address_line1=business.address_line1,
        address_line2=business.address_line2,
        city=business.city,
        state=business.state,
        postal_code=business.postal_code,
        onboarding_status=business.onboarding_status,
        submitted_at=business.submitted_at,
        reviewed_at=business.reviewed_at,
        rejection_reason=business.rejection_reason,
        is_active=business.is_active,
        my_role=my_role,
        document_count=document_count,
        created_at=business.created_at,
    )


def _to_member_out(membership: BusinessMembership, user: User) -> BusinessMemberOut:
    return BusinessMemberOut(
        id=membership.id,
        business_account_id=membership.business_account_id,
        user_id=membership.user_id,
        user_email=user.email,
        user_full_name=user.full_name,
        member_role=membership.member_role,
        status=membership.status,
        created_at=membership.created_at,
    )


def _count_active_owners(db: Session, business_id: uuid.UUID) -> int:
    count = db.scalar(
        select(func.count(BusinessMembership.id)).where(
            BusinessMembership.business_account_id == business_id,
            BusinessMembership.member_role == BusinessMembershipRole.OWNER,
            BusinessMembership.status == MembershipStatus.ACTIVE,
        )
    )
    return int(count or 0)


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def create_business_account(
    db: Session,
    *,
    creator: User,
    payload: BusinessCreateRequest,
    ip_address: str | None = None,
) -> BusinessAccountOut:
    """Create a business account in draft onboarding state and assign creator as Owner."""
    _validate_user_compatible_with_business(creator.role, payload.account_type)

    business = BusinessAccount(
        account_type=payload.account_type,
        legal_name=payload.legal_name.strip(),
        trade_name=_clean_optional(payload.trade_name),
        registration_number=_clean_optional(payload.registration_number),
        tax_id=_clean_optional(payload.tax_id),
        country=payload.country,
        default_currency=payload.default_currency,
        contact_email=normalize_email(payload.contact_email)
        if payload.contact_email
        else creator.email,
        contact_phone=_clean_optional(payload.contact_phone),
        website=_clean_optional(payload.website),
        address_line1=_clean_optional(payload.address_line1),
        address_line2=_clean_optional(payload.address_line2),
        city=_clean_optional(payload.city),
        state=_clean_optional(payload.state),
        postal_code=_clean_optional(payload.postal_code),
        onboarding_status=OnboardingStatus.DRAFT,
        is_active=True,
    )
    db.add(business)
    db.flush()

    membership = BusinessMembership(
        business_account_id=business.id,
        user_id=creator.id,
        member_role=BusinessMembershipRole.OWNER,
        status=MembershipStatus.ACTIVE,
        added_by_user_id=creator.id,
    )
    db.add(membership)

    record_audit_event(
        db,
        actor_user_id=creator.id,
        action="business_created",
        entity_type="business_account",
        entity_id=business.id,
        details={
            "account_type": business.account_type.value,
            "legal_name": business.legal_name,
        },
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(business)

    return _to_business_out(business, my_role=membership.member_role, document_count=0)


def list_user_businesses(db: Session, *, user: User) -> list[BusinessAccountOut]:
    """Return all active business accounts where the user holds an active membership."""
    rows = db.execute(
        select(BusinessAccount, BusinessMembership.member_role)
        .join(
            BusinessMembership,
            BusinessMembership.business_account_id == BusinessAccount.id,
        )
        .where(
            BusinessMembership.user_id == user.id,
            BusinessMembership.status == MembershipStatus.ACTIVE,
            BusinessAccount.is_active.is_(True),
        )
        .order_by(BusinessAccount.created_at.desc())
    ).all()

    return [
        _to_business_out(business, my_role=member_role)
        for business, member_role in rows
    ]


def update_business_onboarding_profile(
    db: Session,
    *,
    business: BusinessAccount,
    actor: User,
    my_role: BusinessMembershipRole,
    payload: BusinessOnboardingUpdateRequest,
    ip_address: str | None = None,
) -> BusinessAccountOut:
    """Update business onboarding profile details when in draft or rejected state."""
    if business.onboarding_status not in (
        OnboardingStatus.DRAFT,
        OnboardingStatus.REJECTED,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Onboarding profile cannot be edited while status is {business.onboarding_status.value}.",
        )

    updates = payload.model_dump(exclude_unset=True)
    for field, val in updates.items():
        if field == "contact_email" and val is not None:
            setattr(business, field, normalize_email(val))
        elif isinstance(val, str) and field not in ("country", "default_currency"):
            setattr(business, field, val.strip() or None if field != "legal_name" else val.strip())
        else:
            setattr(business, field, val)

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="onboarding_profile_updated",
        entity_type="business_account",
        entity_id=business.id,
        details={"updated_fields": sorted(updates.keys())},
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(business)

    doc_count = db.scalar(
        select(func.count(Document.id)).where(Document.business_account_id == business.id)
    )
    return _to_business_out(business, my_role=my_role, document_count=int(doc_count or 0))


def submit_business_onboarding(
    db: Session,
    *,
    business: BusinessAccount,
    actor: User,
    my_role: BusinessMembershipRole,
    ip_address: str | None = None,
) -> BusinessAccountOut:
    """Validate required onboarding details and documents, then submit for admin review."""
    if business.onboarding_status not in (
        OnboardingStatus.DRAFT,
        OnboardingStatus.REJECTED,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Business onboarding cannot be submitted from status {business.onboarding_status.value}.",
        )

    missing_fields = [
        label
        for attr, label in REQUIRED_ONBOARDING_FIELDS
        if not getattr(business, attr)
    ]
    if missing_fields:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Missing required onboarding details: {', '.join(missing_fields)}.",
        )

    doc_count = int(
        db.scalar(
            select(func.count(Document.id)).where(
                Document.business_account_id == business.id
            )
        )
        or 0
    )
    if doc_count < 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one supporting business document must be uploaded before submission.",
        )

    business.onboarding_status = OnboardingStatus.SUBMITTED
    business.submitted_at = datetime.now(UTC)
    business.rejection_reason = None

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="onboarding_submitted",
        entity_type="business_account",
        entity_id=business.id,
        details={"document_count": doc_count},
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(business)

    return _to_business_out(business, my_role=my_role, document_count=doc_count)


def get_business_onboarding_detail(
    db: Session,
    *,
    business: BusinessAccount,
    my_role: BusinessMembershipRole | None = None,
) -> BusinessOnboardingDetailOut:
    """Return business onboarding profile, uploaded documents, and audit history."""
    docs = list(
        db.scalars(
            select(Document)
            .where(Document.business_account_id == business.id)
            .order_by(Document.created_at.desc())
        ).all()
    )
    logs = list_entity_audit_logs(
        db, entity_type="business_account", entity_id=business.id
    )

    actor_ids = {log.actor_user_id for log in logs if log.actor_user_id is not None}
    actor_emails: dict[uuid.UUID, str] = {}
    if actor_ids:
        user_rows = db.execute(
            select(User.id, User.email).where(User.id.in_(actor_ids))
        ).all()
        actor_emails = {uid: email for uid, email in user_rows}

    audit_items = [
        AuditLogOut(
            id=log.id,
            actor_user_id=log.actor_user_id,
            actor_email=actor_emails.get(log.actor_user_id)
            if log.actor_user_id
            else None,
            action=log.action,
            entity_type=log.entity_type,
            entity_id=log.entity_id,
            details=log.details,
            created_at=log.created_at,
        )
        for log in logs
    ]

    return BusinessOnboardingDetailOut(
        business=_to_business_out(
            business, my_role=my_role, document_count=len(docs)
        ),
        documents=[DocumentOut.model_validate(doc) for doc in docs],
        audit_history=audit_items,
    )


def list_businesses_for_admin(
    db: Session,
    *,
    onboarding_status: OnboardingStatus | None = None,
    page: int = 1,
    page_size: int = 20,
) -> AdminBusinessListResponse:
    """List business onboarding applications for admin review with pagination."""
    doc_counts_subq = (
        select(
            Document.business_account_id,
            func.count(Document.id).label("doc_count"),
        )
        .group_by(Document.business_account_id)
        .subquery()
    )

    stmt = select(
        BusinessAccount,
        func.coalesce(doc_counts_subq.c.doc_count, 0).label("doc_count"),
    ).outerjoin(
        doc_counts_subq,
        doc_counts_subq.c.business_account_id == BusinessAccount.id,
    )
    count_stmt = select(func.count(BusinessAccount.id))

    if onboarding_status is not None:
        stmt = stmt.where(BusinessAccount.onboarding_status == onboarding_status)
        count_stmt = count_stmt.where(
            BusinessAccount.onboarding_status == onboarding_status
        )

    total = int(db.scalar(count_stmt) or 0)
    total_pages = max(1, math.ceil(total / page_size))

    stmt = (
        stmt.order_by(
            BusinessAccount.submitted_at.desc().nullslast(),
            BusinessAccount.created_at.desc(),
            BusinessAccount.id.asc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )

    rows = db.execute(stmt).all()
    return AdminBusinessListResponse(
        items=[
            _to_business_out(business, document_count=int(doc_count or 0))
            for business, doc_count in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def review_business_onboarding(
    db: Session,
    *,
    business_id: uuid.UUID,
    admin_user: User,
    payload: AdminBusinessReviewRequest,
    ip_address: str | None = None,
) -> BusinessOnboardingDetailOut:
    """Transition a submitted business application to under_review, approved, or rejected."""
    business = db.get(BusinessAccount, business_id)
    if business is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business account not found.",
        )

    target_status = OnboardingStatus(payload.decision)

    if target_status == OnboardingStatus.UNDER_REVIEW:
        if business.onboarding_status not in (
            OnboardingStatus.SUBMITTED,
            OnboardingStatus.UNDER_REVIEW,
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only submitted applications can be moved to under_review.",
            )
    elif target_status in (OnboardingStatus.APPROVED, OnboardingStatus.REJECTED):
        if business.onboarding_status not in (
            OnboardingStatus.SUBMITTED,
            OnboardingStatus.UNDER_REVIEW,
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only submitted or under_review applications can be approved or rejected.",
            )

    now = datetime.now(UTC)

    # Apply any explicit per-document review decisions
    explicit_doc_ids: set[uuid.UUID] = set()
    if payload.document_decisions:
        docs_by_id = {
            doc.id: doc
            for doc in db.scalars(
                select(Document).where(Document.business_account_id == business.id)
            ).all()
        }
        for item in payload.document_decisions:
            doc = docs_by_id.get(item.document_id)
            if doc is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Document {item.document_id} does not belong to this business.",
                )
            doc.review_status = item.review_status
            doc.review_notes = item.review_notes
            doc.reviewed_by_user_id = admin_user.id
            doc.reviewed_at = now
            explicit_doc_ids.add(doc.id)

    business.onboarding_status = target_status
    business.reviewed_by_user_id = admin_user.id
    business.reviewed_at = now

    if target_status == OnboardingStatus.APPROVED:
        business.rejection_reason = None
        # Approve any pending documents not explicitly decided
        pending_docs = db.scalars(
            select(Document).where(
                Document.business_account_id == business.id,
                Document.review_status == DocumentReviewStatus.PENDING,
            )
        ).all()
        for doc in pending_docs:
            if doc.id not in explicit_doc_ids:
                doc.review_status = DocumentReviewStatus.APPROVED
                doc.reviewed_by_user_id = admin_user.id
                doc.reviewed_at = now
    elif target_status == OnboardingStatus.REJECTED:
        business.rejection_reason = (
            payload.rejection_reason.strip() if payload.rejection_reason else None
        )
    else:
        business.rejection_reason = None

    record_audit_event(
        db,
        actor_user_id=admin_user.id,
        action=f"onboarding_{target_status.value}",
        entity_type="business_account",
        entity_id=business.id,
        details={
            "decision": target_status.value,
            "rejection_reason": business.rejection_reason,
        },
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(business)

    return get_business_onboarding_detail(db, business=business)


def list_business_members(
    db: Session,
    *,
    business_id: uuid.UUID,
) -> list[BusinessMemberOut]:
    """List all members belonging to a business account."""
    rows = db.execute(
        select(BusinessMembership, User)
        .join(User, User.id == BusinessMembership.user_id)
        .where(BusinessMembership.business_account_id == business_id)
        .order_by(BusinessMembership.created_at.asc())
    ).all()

    return [_to_member_out(membership, user) for membership, user in rows]


def add_business_member(
    db: Session,
    *,
    business: BusinessAccount,
    actor: User,
    payload: BusinessMemberAddRequest,
) -> BusinessMemberOut:
    """Add an existing active user to a business account."""
    target_email = normalize_email(payload.email)
    target_user = db.scalar(select(User).where(User.email == target_email))
    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No registered user found with that email address.",
        )

    if target_user.status != UserStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot add a suspended or deactivated user.",
        )

    _validate_user_compatible_with_business(target_user.role, business.account_type)

    existing = db.scalar(
        select(BusinessMembership).where(
            BusinessMembership.business_account_id == business.id,
            BusinessMembership.user_id == target_user.id,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member of this business account.",
        )

    membership = BusinessMembership(
        business_account_id=business.id,
        user_id=target_user.id,
        member_role=payload.member_role,
        status=MembershipStatus.ACTIVE,
        added_by_user_id=actor.id,
    )
    db.add(membership)
    db.commit()
    db.refresh(membership)
    return _to_member_out(membership, target_user)


def update_business_member(
    db: Session,
    *,
    business_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: BusinessMemberUpdateRequest,
) -> BusinessMemberOut:
    """Update a member's role or status while protecting the last active owner."""
    membership = db.scalar(
        select(BusinessMembership).where(
            BusinessMembership.id == membership_id,
            BusinessMembership.business_account_id == business_id,
        )
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business membership not found.",
        )

    is_currently_active_owner = (
        membership.member_role == BusinessMembershipRole.OWNER
        and membership.status == MembershipStatus.ACTIVE
    )
    new_role = payload.member_role or membership.member_role
    new_status = payload.status or membership.status
    will_remain_active_owner = (
        new_role == BusinessMembershipRole.OWNER and new_status == MembershipStatus.ACTIVE
    )

    if is_currently_active_owner and not will_remain_active_owner:
        if _count_active_owners(db, business_id) <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot demote or suspend the last active business owner.",
            )

    membership.member_role = new_role
    membership.status = new_status
    db.commit()
    db.refresh(membership)

    user = db.get(User, membership.user_id)
    assert user is not None
    return _to_member_out(membership, user)


def remove_business_member(
    db: Session,
    *,
    business_id: uuid.UUID,
    membership_id: uuid.UUID,
) -> None:
    """Remove a user from a business account while protecting the last active owner."""
    membership = db.scalar(
        select(BusinessMembership).where(
            BusinessMembership.id == membership_id,
            BusinessMembership.business_account_id == business_id,
        )
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business membership not found.",
        )

    if (
        membership.member_role == BusinessMembershipRole.OWNER
        and membership.status == MembershipStatus.ACTIVE
        and _count_active_owners(db, business_id) <= 1
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot remove the last active business owner.",
        )

    db.delete(membership)
    db.commit()
