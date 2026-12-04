"""Supplier verification, KYC document custody, and admin approval service."""

from datetime import UTC, datetime
import logging
import math
import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.storage import S3StorageService, validate_document_bytes
from app.services import notification_service
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
    BusinessType,
    MembershipStatus,
    OnboardingStatus,
)
from app.models.supplier import (
    SupplierDocument,
    SupplierDocumentReviewStatus,
    SupplierDocumentType,
    SupplierProfile,
    SupplierVerificationStatus,
)
from app.models.user import PlatformRole, User
from app.schemas.business import AuditLogOut
from app.schemas.supplier import (
    AdminSupplierListResponse,
    AdminSupplierReviewRequest,
    SupplierDetailOut,
    SupplierDocumentDeleteResponse,
    SupplierDocumentDownloadResponse,
    SupplierDocumentOut,
    SupplierProfileOut,
    SupplierProfileUpsertRequest,
)
from app.services.audit_service import list_entity_audit_logs, record_audit_event
from app.services.auth_service import normalize_email

logger = logging.getLogger("khushi.suppliers")


def _clean_opt(val: str | None) -> str | None:
    if val is None:
        return None
    stripped = val.strip()
    return stripped or None


def _to_supplier_out(
    profile: SupplierProfile,
    business: BusinessAccount,
    *,
    doc_count: int = 0,
) -> SupplierProfileOut:
    return SupplierProfileOut(
        id=profile.id,
        business_account_id=profile.business_account_id,
        legal_name=business.legal_name,
        display_name=profile.display_name,
        registration_number=business.registration_number,
        tax_id=business.tax_id,
        contact_email=business.contact_email,
        contact_phone=business.contact_phone,
        address_line1=business.address_line1,
        city=business.city,
        state=business.state,
        postal_code=business.postal_code,
        country=business.country,
        years_in_business=profile.years_in_business,
        specialties=profile.specialties,
        origin_hub=profile.origin_hub,
        trade_membership_body=profile.trade_membership_body,
        trade_membership_number=profile.trade_membership_number,
        kyc_summary_notes=profile.kyc_summary_notes,
        verification_status=profile.verification_status,
        submitted_at=profile.submitted_at,
        reviewed_at=profile.reviewed_at,
        status_reason=profile.status_reason,
        document_count=doc_count,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


def ensure_supplier_business(business: BusinessAccount) -> None:
    """Reject non-supplier businesses from accessing supplier verification flows."""
    if business.account_type != BusinessType.SUPPLIER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only supplier business accounts can access supplier verification.",
        )


def get_supplier_profile_for_business(
    db: Session, *, business_id: uuid.UUID
) -> SupplierProfile | None:
    return db.scalar(
        select(SupplierProfile).where(
            SupplierProfile.business_account_id == business_id
        )
    )


def require_approved_supplier_profile(
    db: Session, *, business: BusinessAccount
) -> SupplierProfile:
    """Enforce that a supplier business has an Approved SupplierProfile."""
    ensure_supplier_business(business)
    profile = get_supplier_profile_for_business(db, business_id=business.id)
    if profile is None or profile.verification_status != SupplierVerificationStatus.APPROVED:
        current = profile.verification_status.value if profile else "not_submitted"
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Supplier verification must be approved before managing diamond inventory (current status: {current}).",
        )
    return profile


def _ensure_supplier_editable(profile: SupplierProfile) -> None:
    """Enforce profile and KYC lock when pending review, approved, or suspended."""
    if profile.verification_status == SupplierVerificationStatus.SUSPENDED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Suspended supplier profiles cannot be modified.",
        )
    if profile.verification_status == SupplierVerificationStatus.APPROVED or (
        profile.verification_status == SupplierVerificationStatus.PENDING
        and profile.submitted_at is not None
    ):
        label = (
            "submitted_pending_review"
            if profile.verification_status == SupplierVerificationStatus.PENDING
            else profile.verification_status.value
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Supplier profile cannot be modified while verification is {label}.",
        )


def upsert_supplier_profile(
    db: Session,
    *,
    business: BusinessAccount,
    actor: User,
    payload: SupplierProfileUpsertRequest,
    ip_address: str | None = None,
) -> SupplierProfileOut:
    """Create or update a supplier profile and associated business credentials."""
    ensure_supplier_business(business)

    profile = get_supplier_profile_for_business(db, business_id=business.id)
    if profile is not None:
        _ensure_supplier_editable(profile)

    is_new = profile is None
    if profile is None:
        profile = SupplierProfile(
            business_account_id=business.id,
            display_name=payload.display_name.strip(),
            verification_status=SupplierVerificationStatus.PENDING,
        )
        db.add(profile)
    else:
        profile.display_name = payload.display_name.strip()

    profile.years_in_business = payload.years_in_business
    profile.specialties = _clean_opt(payload.specialties)
    profile.origin_hub = _clean_opt(payload.origin_hub)
    profile.trade_membership_body = _clean_opt(payload.trade_membership_body)
    profile.trade_membership_number = _clean_opt(payload.trade_membership_number)
    profile.kyc_summary_notes = _clean_opt(payload.kyc_summary_notes)

    # Sync credential fields onto BusinessAccount only when onboarding is still editable
    if (
        profile.verification_status != SupplierVerificationStatus.APPROVED
        and business.onboarding_status
        in (OnboardingStatus.DRAFT, OnboardingStatus.REJECTED)
    ):
        if payload.registration_number is not None:
            business.registration_number = _clean_opt(payload.registration_number)
        if payload.tax_id is not None:
            business.tax_id = _clean_opt(payload.tax_id)
        if payload.contact_email is not None:
            business.contact_email = normalize_email(payload.contact_email)
        if payload.contact_phone is not None:
            business.contact_phone = _clean_opt(payload.contact_phone)
        if payload.address_line1 is not None:
            business.address_line1 = _clean_opt(payload.address_line1)
        if payload.city is not None:
            business.city = _clean_opt(payload.city)
        if payload.state is not None:
            business.state = _clean_opt(payload.state)
        if payload.postal_code is not None:
            business.postal_code = _clean_opt(payload.postal_code)

    db.flush()
    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="supplier_profile_created" if is_new else "supplier_profile_updated",
        entity_type="supplier_profile",
        entity_id=profile.id,
        details={"business_account_id": str(business.id)},
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(profile)
    db.refresh(business)

    doc_count = int(
        db.scalar(
            select(func.count(SupplierDocument.id)).where(
                SupplierDocument.supplier_profile_id == profile.id
            )
        )
        or 0
    )
    return _to_supplier_out(profile, business, doc_count=doc_count)


def upload_supplier_kyc_document(
    db: Session,
    *,
    business: BusinessAccount,
    actor: User,
    document_type: SupplierDocumentType,
    filename: str,
    content: bytes,
    declared_content_type: str | None,
    storage: S3StorageService,
    settings: Settings,
    ip_address: str | None = None,
) -> SupplierDocument:
    """Validate and upload a private supplier KYC document to MinIO/S3."""
    ensure_supplier_business(business)
    profile = get_supplier_profile_for_business(db, business_id=business.id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Create your supplier profile before uploading KYC documents.",
        )

    _ensure_supplier_editable(profile)

    detected_mime, ext, safe_name, checksum = validate_document_bytes(
        content=content,
        filename=filename,
        declared_content_type=declared_content_type,
        max_size_bytes=settings.MAX_DOCUMENT_SIZE_BYTES,
    )

    storage_key = storage.build_supplier_kyc_key(
        supplier_profile_id=profile.id,
        document_type=document_type.value,
        extension=ext,
    )
    storage.put_private_object(
        storage_key=storage_key,
        content=content,
        content_type=detected_mime,
    )

    try:
        doc = SupplierDocument(
            supplier_profile_id=profile.id,
            uploaded_by_user_id=actor.id,
            document_type=document_type,
            storage_provider=storage.provider_name,
            bucket_name=storage.bucket_name,
            storage_key=storage_key,
            original_filename=safe_name,
            mime_type=detected_mime,
            file_size_bytes=len(content),
            sha256_checksum=checksum,
            review_status=SupplierDocumentReviewStatus.PENDING,
        )
        db.add(doc)
        db.flush()

        record_audit_event(
            db,
            actor_user_id=actor.id,
            action="supplier_kyc_uploaded",
            entity_type="supplier_profile",
            entity_id=profile.id,
            details={
                "document_id": str(doc.id),
                "document_type": document_type.value,
                "filename": safe_name,
            },
            ip_address=ip_address,
        )
        db.commit()
    except Exception:
        db.rollback()
        storage.delete_object(storage_key=storage_key)
        raise
    db.refresh(doc)
    return doc


def submit_supplier_verification(
    db: Session,
    *,
    business: BusinessAccount,
    actor: User,
    ip_address: str | None = None,
) -> SupplierProfileOut:
    """Validate required credentials & KYC docs and submit for admin approval."""
    ensure_supplier_business(business)
    profile = get_supplier_profile_for_business(db, business_id=business.id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Supplier profile must be created before submission.",
        )

    if profile.verification_status not in (
        SupplierVerificationStatus.PENDING,
        SupplierVerificationStatus.REJECTED,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot submit supplier verification from status {profile.verification_status.value}.",
        )
    if (
        profile.verification_status == SupplierVerificationStatus.PENDING
        and profile.submitted_at is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Supplier verification has already been submitted and is pending admin review.",
        )

    missing = []
    for attr, label in [
        ("registration_number", "Business registration number"),
        ("tax_id", "Tax ID / GSTIN"),
        ("contact_email", "Contact email"),
        ("contact_phone", "Contact phone"),
        ("city", "City"),
    ]:
        if not getattr(business, attr):
            missing.append(label)
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Missing required supplier credentials: {', '.join(missing)}.",
        )

    doc_count = int(
        db.scalar(
            select(func.count(SupplierDocument.id)).where(
                SupplierDocument.supplier_profile_id == profile.id
            )
        )
        or 0
    )
    if doc_count < 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one supplier KYC document must be uploaded before submitting.",
        )

    profile.verification_status = SupplierVerificationStatus.PENDING
    profile.submitted_at = datetime.now(UTC)
    profile.status_reason = None

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="supplier_verification_submitted",
        entity_type="supplier_profile",
        entity_id=profile.id,
        details={"document_count": doc_count},
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(profile)
    return _to_supplier_out(profile, business, doc_count=doc_count)


def delete_supplier_kyc_document(
    db: Session,
    *,
    business: BusinessAccount,
    document_id: uuid.UUID,
    actor: User,
    storage: S3StorageService,
    ip_address: str | None = None,
) -> tuple[SupplierDocumentDeleteResponse, int]:
    """Delete a supplier KYC document (DB first, then safe storage cleanup)."""
    ensure_supplier_business(business)
    profile = get_supplier_profile_for_business(db, business_id=business.id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier profile has not been created yet.",
        )
    _ensure_supplier_editable(profile)

    doc = db.scalar(
        select(SupplierDocument).where(
            SupplierDocument.id == document_id,
            SupplierDocument.supplier_profile_id == profile.id,
        )
    )
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier KYC document not found.",
        )

    doc_id = doc.id
    storage_key = doc.storage_key
    doc_type_val = doc.document_type.value
    filename = doc.original_filename

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="supplier_kyc_deleted",
        entity_type="supplier_profile",
        entity_id=profile.id,
        details={
            "document_id": str(doc_id),
            "document_type": doc_type_val,
            "filename": filename,
        },
        ip_address=ip_address,
    )
    db.delete(doc)
    db.commit()

    try:
        storage.delete_object(storage_key=storage_key)
    except Exception as exc:
        logger.error(
            "Orphaned S3 object after supplier KYC DB deletion storage_key=%s document_id=%s profile_id=%s error=%s",
            storage_key,
            doc_id,
            profile.id,
            exc,
        )
        record_audit_event(
            db,
            actor_user_id=actor.id,
            action="supplier_kyc_storage_orphan_logged",
            entity_type="supplier_profile",
            entity_id=profile.id,
            details={
                "document_id": str(doc_id),
                "storage_key": storage_key,
                "error": exc.__class__.__name__,
            },
            ip_address=ip_address,
        )
        db.commit()
        return (
            SupplierDocumentDeleteResponse(
                document_id=doc_id,
                db_deleted=True,
                storage_deleted=False,
                warning=(
                    "Document record was deleted, but object storage cleanup failed; "
                    "the orphaned key has been logged for deferred cleanup."
                ),
            ),
            status.HTTP_202_ACCEPTED,
        )

    return (
        SupplierDocumentDeleteResponse(
            document_id=doc_id,
            db_deleted=True,
            storage_deleted=True,
            warning=None,
        ),
        status.HTTP_200_OK,
    )


def get_supplier_detail(
    db: Session,
    *,
    profile: SupplierProfile,
) -> SupplierDetailOut:
    """Return full supplier profile, KYC documents, and audit history."""
    business = db.get(BusinessAccount, profile.business_account_id)
    assert business is not None

    docs = list(
        db.scalars(
            select(SupplierDocument)
            .where(SupplierDocument.supplier_profile_id == profile.id)
            .order_by(SupplierDocument.created_at.desc())
        ).all()
    )
    logs = list_entity_audit_logs(
        db, entity_type="supplier_profile", entity_id=profile.id
    )
    actor_ids = {log.actor_user_id for log in logs if log.actor_user_id is not None}
    actor_emails: dict[uuid.UUID, str] = {}
    if actor_ids:
        actor_emails = dict(
            db.execute(
                select(User.id, User.email).where(User.id.in_(actor_ids))
            ).all()
        )

    return SupplierDetailOut(
        supplier=_to_supplier_out(profile, business, doc_count=len(docs)),
        documents=[SupplierDocumentOut.model_validate(d) for d in docs],
        audit_history=[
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
        ],
    )


def get_supplier_document_download_url(
    db: Session,
    *,
    document_id: uuid.UUID,
    actor: User,
    storage: S3StorageService,
    settings: Settings,
    ip_address: str | None = None,
) -> SupplierDocumentDownloadResponse:
    """Authorize supplier member or admin and return short-lived presigned URL."""
    doc = db.get(SupplierDocument, document_id)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier document not found.",
        )

    profile = db.get(SupplierProfile, doc.supplier_profile_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier profile not found.",
        )

    if actor.role != PlatformRole.ADMIN:
        business = db.get(BusinessAccount, profile.business_account_id)
        if business is None or not business.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Business account is inactive.",
            )
        if profile.verification_status == SupplierVerificationStatus.SUSPENDED:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Suspended supplier KYC documents cannot be accessed.",
            )
        membership = db.scalar(
            select(BusinessMembership).where(
                BusinessMembership.business_account_id == profile.business_account_id,
                BusinessMembership.user_id == actor.id,
                BusinessMembership.status == MembershipStatus.ACTIVE,
                BusinessMembership.member_role.in_(
                    [BusinessMembershipRole.OWNER, BusinessMembershipRole.MANAGER]
                ),
            )
        )
        if membership is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this supplier KYC document.",
            )

    url = storage.generate_presigned_download_url(
        storage_key=doc.storage_key,
        filename=doc.original_filename,
        content_type=doc.mime_type,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
    )
    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="supplier_kyc_download_url_issued",
        entity_type="supplier_profile",
        entity_id=profile.id,
        details={"document_id": str(doc.id)},
        ip_address=ip_address,
    )
    db.commit()

    return SupplierDocumentDownloadResponse(
        document_id=doc.id,
        download_url=url,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
        filename=doc.original_filename,
        mime_type=doc.mime_type,
    )


def list_suppliers_for_admin(
    db: Session,
    *,
    verification_status: SupplierVerificationStatus | None = None,
    page: int = 1,
    page_size: int = 20,
) -> AdminSupplierListResponse:
    """List supplier verification applications for admin review with pagination."""
    doc_counts = (
        select(
            SupplierDocument.supplier_profile_id,
            func.count(SupplierDocument.id).label("doc_count"),
        )
        .group_by(SupplierDocument.supplier_profile_id)
        .subquery()
    )

    stmt = (
        select(
            SupplierProfile,
            BusinessAccount,
            func.coalesce(doc_counts.c.doc_count, 0).label("doc_count"),
        )
        .join(
            BusinessAccount,
            BusinessAccount.id == SupplierProfile.business_account_id,
        )
        .outerjoin(
            doc_counts,
            doc_counts.c.supplier_profile_id == SupplierProfile.id,
        )
    )
    count_stmt = select(func.count(SupplierProfile.id))

    if verification_status is not None:
        stmt = stmt.where(SupplierProfile.verification_status == verification_status)
        count_stmt = count_stmt.where(
            SupplierProfile.verification_status == verification_status
        )

    total = int(db.scalar(count_stmt) or 0)
    total_pages = max(1, math.ceil(total / page_size))

    stmt = (
        stmt.order_by(
            SupplierProfile.submitted_at.desc().nullslast(),
            SupplierProfile.created_at.desc(),
            SupplierProfile.id.asc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    )

    rows = db.execute(stmt).all()
    return AdminSupplierListResponse(
        items=[
            _to_supplier_out(profile, business, doc_count=int(cnt or 0))
            for profile, business, cnt in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def review_supplier_verification(
    db: Session,
    *,
    supplier_profile_id: uuid.UUID,
    admin_user: User,
    payload: AdminSupplierReviewRequest,
    ip_address: str | None = None,
) -> SupplierDetailOut:
    """Admin decision to approve, reject, or suspend a supplier profile."""
    profile = db.get(SupplierProfile, supplier_profile_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier profile not found.",
        )

    target = SupplierVerificationStatus(payload.decision)
    now = datetime.now(UTC)

    if target == SupplierVerificationStatus.APPROVED:
        if profile.submitted_at is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Supplier must submit verification documents before approval.",
            )
        doc_count = int(
            db.scalar(
                select(func.count(SupplierDocument.id)).where(
                    SupplierDocument.supplier_profile_id == profile.id
                )
            )
            or 0
        )
        if doc_count < 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot approve a supplier with zero KYC documents.",
            )
        profile.status_reason = None
        for doc in db.scalars(
            select(SupplierDocument).where(
                SupplierDocument.supplier_profile_id == profile.id,
                SupplierDocument.review_status == SupplierDocumentReviewStatus.PENDING,
            )
        ).all():
            doc.review_status = SupplierDocumentReviewStatus.APPROVED
            doc.reviewed_by_user_id = admin_user.id
            doc.reviewed_at = now
    else:
        profile.status_reason = (
            payload.status_reason.strip() if payload.status_reason else None
        )

    profile.verification_status = target
    profile.reviewed_by_user_id = admin_user.id
    profile.reviewed_at = now

    record_audit_event(
        db,
        actor_user_id=admin_user.id,
        action=f"supplier_verification_{target.value}",
        entity_type="supplier_profile",
        entity_id=profile.id,
        details={"decision": target.value, "status_reason": profile.status_reason},
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(profile)
    notification_service.notify_supplier_team(
        db,
        supplier_profile_id=profile.id,
        event_type="supplier_verification_updated",
        title=f"Supplier Verification: {target.value.replace('_', ' ').title()}",
        message=f"Your supplier verification status is now {target.value}.",
        idempotency_key_prefix=f"sup_verif:{profile.id}:{target.value}:{int(now.timestamp())}",
        settings=get_settings(),
        entity_type="supplier_profile",
        entity_id=profile.id,
        action_url="/supplier",
    )
    db.commit()
    return get_supplier_detail(db, profile=profile)
