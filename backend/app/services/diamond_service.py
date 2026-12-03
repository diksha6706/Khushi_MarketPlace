"""Diamond catalogue, multi-certificate, media custody, moderation, and search service."""

from datetime import UTC, datetime
from decimal import Decimal, ROUND_HALF_UP
import logging
import math
import uuid

from fastapi import HTTPException, status
from sqlalchemy import Select, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.core.storage import (
    S3StorageService,
    validate_diamond_media_bytes,
    validate_document_bytes,
)
from app.models.business import BusinessAccount
from app.models.diamond import (
    Diamond,
    DiamondCertification,
    DiamondClarity,
    DiamondColor,
    DiamondFluorescence,
    DiamondGrade,
    DiamondListingStatus,
    DiamondMedia,
    DiamondMediaType,
    DiamondOrigin,
    DiamondShape,
    LabName,
)
from app.models.supplier import SupplierProfile, SupplierVerificationStatus
from app.models.user import PlatformRole, User
from app.schemas.business import AuditLogOut
from app.schemas.diamond import (
    AdminDiamondModerationRequest,
    DiamondAdminDetailOut,
    DiamondAssetDeleteResponse,
    DiamondCertificationCreate,
    DiamondCertificationOut,
    DiamondCreateRequest,
    DiamondListResponse,
    DiamondMediaOut,
    DiamondOut,
    DiamondUpdateRequest,
    PublicDiamondListResponse,
    PublicDiamondOut,
    SignedAssetUrlResponse,
)
from app.services.audit_service import list_entity_audit_logs, record_audit_event
from app.services.supplier_service import require_approved_supplier_profile

logger = logging.getLogger("khushi.diamonds")


def _escape_like_term(raw: str) -> str:
    escaped = (
        raw.strip()
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    return f"%{escaped}%"


def _safe_delete_storage_after_commit(
    db: Session,
    *,
    asset_type: str,
    asset_id: uuid.UUID,
    diamond_id: uuid.UUID,
    storage_key: str | None,
    actor_id: uuid.UUID,
    storage: S3StorageService,
    ip_address: str | None = None,
) -> tuple[DiamondAssetDeleteResponse, int]:
    """Delete private S3 object after DB commit; log orphan and return 202 if cleanup fails."""
    if not storage_key:
        return (
            DiamondAssetDeleteResponse(
                asset_id=asset_id,
                db_deleted=True,
                storage_deleted=True,
                warning=None,
            ),
            status.HTTP_200_OK,
        )

    try:
        storage.delete_object(storage_key=storage_key)
    except Exception as exc:
        logger.error(
            "Orphaned S3 object after diamond %s DB deletion storage_key=%s asset_id=%s diamond_id=%s error=%s",
            asset_type,
            storage_key,
            asset_id,
            diamond_id,
            exc,
        )
        record_audit_event(
            db,
            actor_user_id=actor_id,
            action="diamond_asset_storage_orphan_logged",
            entity_type="diamond",
            entity_id=diamond_id,
            details={
                "asset_type": asset_type,
                "asset_id": str(asset_id),
                "storage_key": storage_key,
                "error": exc.__class__.__name__,
            },
            ip_address=ip_address,
        )
        db.commit()
        return (
            DiamondAssetDeleteResponse(
                asset_id=asset_id,
                db_deleted=True,
                storage_deleted=False,
                warning=(
                    "Asset record was deleted, but object storage cleanup failed; "
                    "the orphaned key has been logged for deferred cleanup."
                ),
            ),
            status.HTTP_202_ACCEPTED,
        )

    return (
        DiamondAssetDeleteResponse(
            asset_id=asset_id,
            db_deleted=True,
            storage_deleted=True,
            warning=None,
        ),
        status.HTTP_200_OK,
    )


def _compute_total_price(carat: Decimal, price_per_carat: Decimal) -> Decimal:
    return (carat * price_per_carat).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _to_cert_out(
    cert: DiamondCertification,
    storage: S3StorageService | None = None,
    settings: Settings | None = None,
) -> DiamondCertificationOut:
    has_file = bool(cert.certificate_storage_key)
    dl_url = None
    if has_file and storage is not None and cert.certificate_storage_key:
        try:
            dl_url = storage.generate_presigned_download_url(
                storage_key=cert.certificate_storage_key,
                filename=cert.certificate_filename or f"{cert.lab_name.value}-{cert.certificate_number}.pdf",
                content_type=cert.certificate_mime_type or "application/pdf",
                expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS if settings else 300,
            )
        except HTTPException:
            dl_url = None

    return DiamondCertificationOut(
        id=cert.id,
        diamond_id=cert.diamond_id,
        lab_name=cert.lab_name,
        certificate_number=cert.certificate_number,
        issue_date=cert.issue_date,
        verification_url=cert.verification_url,
        certificate_filename=cert.certificate_filename,
        certificate_mime_type=cert.certificate_mime_type,
        certificate_size_bytes=cert.certificate_size_bytes,
        has_file=has_file,
        download_url=dl_url,
        created_at=cert.created_at,
    )


def _to_media_out(
    media: DiamondMedia,
    storage: S3StorageService | None = None,
    settings: Settings | None = None,
) -> DiamondMediaOut:
    access_url = None
    if storage is not None:
        try:
            access_url = storage.generate_presigned_download_url(
                storage_key=media.storage_key,
                filename=media.original_filename,
                content_type=media.mime_type,
                expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS if settings else 300,
            )
        except HTTPException:
            access_url = None

    return DiamondMediaOut(
        id=media.id,
        diamond_id=media.diamond_id,
        media_type=media.media_type,
        original_filename=media.original_filename,
        mime_type=media.mime_type,
        file_size_bytes=media.file_size_bytes,
        sort_order=media.sort_order,
        is_primary=media.is_primary,
        access_url=access_url,
        created_at=media.created_at,
    )


def _to_diamond_out(
    diamond: Diamond,
    supplier_profile: SupplierProfile,
    storage: S3StorageService | None = None,
    settings: Settings | None = None,
) -> DiamondOut:
    return DiamondOut(
        id=diamond.id,
        supplier_profile_id=diamond.supplier_profile_id,
        supplier_display_name=supplier_profile.display_name,
        supplier_origin_hub=supplier_profile.origin_hub,
        sku=diamond.sku,
        title=diamond.title,
        description=diamond.description,
        origin_type=diamond.origin_type,
        shape=diamond.shape,
        carat=diamond.carat,
        color=diamond.color,
        clarity=diamond.clarity,
        cut=diamond.cut,
        polish=diamond.polish,
        symmetry=diamond.symmetry,
        fluorescence=diamond.fluorescence,
        measurements_mm=diamond.measurements_mm,
        table_pct=diamond.table_pct,
        depth_pct=diamond.depth_pct,
        currency=diamond.currency,
        price_per_carat=diamond.price_per_carat,
        total_price=diamond.total_price,
        quantity_available=diamond.quantity_available,
        sellable_quantity=max(0, diamond.quantity_available - diamond.quantity_reserved),
        is_available=diamond.is_available,
        listing_status=diamond.listing_status,
        moderation_reason=diamond.moderation_reason,
        published_at=diamond.published_at,
        is_demo=diamond.is_demo,
        certifications=[
            _to_cert_out(c, storage=storage, settings=settings)
            for c in diamond.certifications
        ],
        media=[
            _to_media_out(m, storage=storage, settings=settings)
            for m in diamond.media
        ],
        created_at=diamond.created_at,
        updated_at=diamond.updated_at,
    )


def _to_public_diamond_out(
    diamond: Diamond,
    supplier_profile: SupplierProfile,
    storage: S3StorageService | None = None,
    settings: Settings | None = None,
) -> PublicDiamondOut:
    """Serialize published diamond with public sellable stock only (no internal reservation details)."""
    sellable_quantity = max(0, diamond.quantity_available - diamond.quantity_reserved)
    return PublicDiamondOut(
        id=diamond.id,
        supplier_profile_id=diamond.supplier_profile_id,
        supplier_display_name=supplier_profile.display_name,
        supplier_origin_hub=supplier_profile.origin_hub,
        sku=diamond.sku,
        title=diamond.title,
        description=diamond.description,
        origin_type=diamond.origin_type,
        shape=diamond.shape,
        carat=diamond.carat,
        color=diamond.color,
        clarity=diamond.clarity,
        cut=diamond.cut,
        polish=diamond.polish,
        symmetry=diamond.symmetry,
        fluorescence=diamond.fluorescence,
        measurements_mm=diamond.measurements_mm,
        table_pct=diamond.table_pct,
        depth_pct=diamond.depth_pct,
        currency=diamond.currency,
        price_per_carat=diamond.price_per_carat,
        total_price=diamond.total_price,
        quantity_available=sellable_quantity,
        is_available=bool(diamond.is_available and sellable_quantity > 0),
        listing_status=diamond.listing_status,
        published_at=diamond.published_at,
        certifications=[
            _to_cert_out(c, storage=storage, settings=settings)
            for c in diamond.certifications
        ],
        media=[
            _to_media_out(m, storage=storage, settings=settings)
            for m in diamond.media
        ],
        created_at=diamond.created_at,
        updated_at=diamond.updated_at,
    )


def _get_supplier_diamond(
    db: Session,
    *,
    supplier_profile_id: uuid.UUID,
    diamond_id: uuid.UUID,
    for_update: bool = False,
) -> Diamond:
    stmt = (
        select(Diamond)
        .options(
            selectinload(Diamond.certifications),
            selectinload(Diamond.media),
        )
        .where(
            Diamond.id == diamond_id,
            Diamond.supplier_profile_id == supplier_profile_id,
        )
    )
    if for_update:
        stmt = stmt.with_for_update(of=Diamond)
    diamond = db.scalar(stmt)
    if diamond is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond listing not found for this supplier.",
        )
    return diamond


def _ensure_diamond_editable(diamond: Diamond) -> None:
    if diamond.listing_status not in (
        DiamondListingStatus.DRAFT,
        DiamondListingStatus.REJECTED,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Listing cannot be edited while status is {diamond.listing_status.value}.",
        )


def create_diamond(
    db: Session,
    *,
    business: BusinessAccount,
    actor: User,
    payload: DiamondCreateRequest,
    ip_address: str | None = None,
) -> DiamondOut:
    """Create a Draft diamond listing (only allowed for Approved suppliers)."""
    supplier_profile = require_approved_supplier_profile(db, business=business)

    total_price = (
        payload.total_price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if payload.total_price is not None
        else _compute_total_price(payload.carat, payload.price_per_carat)
    )

    diamond = Diamond(
        supplier_profile_id=supplier_profile.id,
        created_by_user_id=actor.id,
        sku=payload.sku,
        title=payload.title.strip(),
        description=payload.description.strip() if payload.description else None,
        origin_type=payload.origin_type,
        shape=payload.shape,
        carat=payload.carat,
        color=payload.color,
        clarity=payload.clarity,
        cut=payload.cut,
        polish=payload.polish,
        symmetry=payload.symmetry,
        fluorescence=payload.fluorescence,
        measurements_mm=payload.measurements_mm.strip() if payload.measurements_mm else None,
        table_pct=payload.table_pct,
        depth_pct=payload.depth_pct,
        currency=payload.currency,
        price_per_carat=payload.price_per_carat,
        total_price=total_price,
        quantity_available=payload.quantity_available,
        is_available=True,
        listing_status=DiamondListingStatus.DRAFT,
        is_demo=False,
    )
    db.add(diamond)

    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A diamond with SKU '{payload.sku}' already exists for this supplier.",
        ) from exc

    for cert_req in payload.certifications:
        cert = DiamondCertification(
            diamond_id=diamond.id,
            lab_name=cert_req.lab_name,
            certificate_number=cert_req.certificate_number,
            issue_date=cert_req.issue_date,
            verification_url=cert_req.verification_url,
        )
        db.add(cert)

    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate laboratory certificate number detected.",
        ) from exc

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="diamond_created",
        entity_type="diamond",
        entity_id=diamond.id,
        details={"sku": diamond.sku, "supplier_profile_id": str(supplier_profile.id)},
        ip_address=ip_address,
    )
    db.commit()

    refreshed = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond.id
    )
    return _to_diamond_out(refreshed, supplier_profile)


def update_diamond(
    db: Session,
    *,
    business: BusinessAccount,
    diamond_id: uuid.UUID,
    actor: User,
    payload: DiamondUpdateRequest,
    ip_address: str | None = None,
) -> DiamondOut:
    """Update a Draft or Rejected diamond listing."""
    supplier_profile = require_approved_supplier_profile(db, business=business)
    diamond = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond_id, for_update=True
    )
    _ensure_diamond_editable(diamond)

    updates = payload.model_dump(exclude_unset=True)
    for field, val in updates.items():
        if isinstance(val, str) and field not in ("currency",):
            setattr(diamond, field, val.strip() or None if field != "title" else val.strip())
        else:
            setattr(diamond, field, val)

    if diamond.shape == DiamondShape.ROUND and diamond.cut is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cut grade is required for round brilliant diamonds.",
        )

    if "total_price" not in updates and (
        "carat" in updates or "price_per_carat" in updates
    ):
        diamond.total_price = _compute_total_price(
            diamond.carat, diamond.price_per_carat
        )

    if diamond.quantity_available < diamond.quantity_reserved:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Available quantity ({diamond.quantity_available}) cannot be below "
                f"active reserved inventory ({diamond.quantity_reserved})."
            ),
        )

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="diamond_updated",
        entity_type="diamond",
        entity_id=diamond.id,
        details={"updated_fields": sorted(updates.keys())},
        ip_address=ip_address,
    )
    db.commit()

    refreshed = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond.id
    )
    return _to_diamond_out(refreshed, supplier_profile)


def add_diamond_certification(
    db: Session,
    *,
    business: BusinessAccount,
    diamond_id: uuid.UUID,
    actor: User,
    payload: DiamondCertificationCreate,
    ip_address: str | None = None,
) -> DiamondCertificationOut:
    """Attach an additional laboratory certificate to a diamond."""
    supplier_profile = require_approved_supplier_profile(db, business=business)
    diamond = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond_id
    )
    _ensure_diamond_editable(diamond)

    cert = DiamondCertification(
        diamond_id=diamond.id,
        lab_name=payload.lab_name,
        certificate_number=payload.certificate_number,
        issue_date=payload.issue_date,
        verification_url=payload.verification_url,
    )
    db.add(cert)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Certificate {payload.lab_name.value} #{payload.certificate_number} is already registered.",
        ) from exc

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="diamond_certification_added",
        entity_type="diamond",
        entity_id=diamond.id,
        details={
            "certification_id": str(cert.id),
            "lab_name": cert.lab_name.value,
            "certificate_number": cert.certificate_number,
        },
        ip_address=ip_address,
    )
    db.commit()
    db.refresh(cert)
    return _to_cert_out(cert)


def upload_certification_file(
    db: Session,
    *,
    business: BusinessAccount,
    diamond_id: uuid.UUID,
    cert_id: uuid.UUID,
    actor: User,
    filename: str,
    content: bytes,
    declared_content_type: str | None,
    storage: S3StorageService,
    settings: Settings,
    ip_address: str | None = None,
) -> DiamondCertificationOut:
    """Upload a private PDF/PNG/JPEG certificate file for a diamond certification."""
    supplier_profile = require_approved_supplier_profile(db, business=business)
    diamond = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond_id
    )
    _ensure_diamond_editable(diamond)

    cert = db.scalar(
        select(DiamondCertification).where(
            DiamondCertification.id == cert_id,
            DiamondCertification.diamond_id == diamond.id,
        )
    )
    if cert is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond certification not found.",
        )

    detected_mime, ext, safe_name, checksum = validate_document_bytes(
        content=content,
        filename=filename,
        declared_content_type=declared_content_type,
        max_size_bytes=settings.MAX_DOCUMENT_SIZE_BYTES,
    )
    storage_key = storage.build_diamond_cert_key(
        diamond_id=diamond.id, cert_id=cert.id, extension=ext
    )
    storage.put_private_object(
        storage_key=storage_key,
        content=content,
        content_type=detected_mime,
    )

    old_storage_key = cert.certificate_storage_key
    try:
        cert.certificate_storage_provider = storage.provider_name
        cert.certificate_bucket_name = storage.bucket_name
        cert.certificate_storage_key = storage_key
        cert.certificate_filename = safe_name
        cert.certificate_mime_type = detected_mime
        cert.certificate_size_bytes = len(content)
        cert.certificate_sha256 = checksum

        record_audit_event(
            db,
            actor_user_id=actor.id,
            action="diamond_certification_file_uploaded",
            entity_type="diamond",
            entity_id=diamond.id,
            details={"certification_id": str(cert.id), "filename": safe_name},
            ip_address=ip_address,
        )
        db.commit()
    except Exception:
        db.rollback()
        storage.delete_object(storage_key=storage_key)
        raise

    if old_storage_key and old_storage_key != storage_key:
        storage.delete_object(storage_key=old_storage_key)

    db.refresh(cert)
    return _to_cert_out(cert, storage=storage, settings=settings)


def upload_diamond_media(
    db: Session,
    *,
    business: BusinessAccount,
    diamond_id: uuid.UUID,
    actor: User,
    media_type: DiamondMediaType,
    filename: str,
    content: bytes,
    declared_content_type: str | None,
    is_primary: bool,
    sort_order: int,
    storage: S3StorageService,
    settings: Settings,
    ip_address: str | None = None,
) -> DiamondMediaOut:
    """Validate and upload a diamond image or video to private MinIO/S3."""
    supplier_profile = require_approved_supplier_profile(db, business=business)
    diamond = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond_id
    )
    _ensure_diamond_editable(diamond)

    max_bytes = (
        settings.MAX_MEDIA_IMAGE_SIZE_BYTES
        if media_type == DiamondMediaType.IMAGE
        else settings.MAX_MEDIA_VIDEO_SIZE_BYTES
    )
    detected_mime, ext, safe_name, checksum = validate_diamond_media_bytes(
        media_type=media_type.value,
        content=content,
        filename=filename,
        declared_content_type=declared_content_type,
        max_size_bytes=max_bytes,
    )

    storage_key = storage.build_diamond_media_key(
        diamond_id=diamond.id, media_type=media_type.value, extension=ext
    )
    storage.put_private_object(
        storage_key=storage_key,
        content=content,
        content_type=detected_mime,
    )

    try:
        if is_primary:
            for existing in diamond.media:
                existing.is_primary = False

        media = DiamondMedia(
            diamond_id=diamond.id,
            media_type=media_type,
            storage_provider=storage.provider_name,
            bucket_name=storage.bucket_name,
            storage_key=storage_key,
            original_filename=safe_name,
            mime_type=detected_mime,
            file_size_bytes=len(content),
            sha256_checksum=checksum,
            sort_order=sort_order,
            is_primary=is_primary,
        )
        db.add(media)
        db.flush()

        record_audit_event(
            db,
            actor_user_id=actor.id,
            action="diamond_media_uploaded",
            entity_type="diamond",
            entity_id=diamond.id,
            details={
                "media_id": str(media.id),
                "media_type": media_type.value,
                "filename": safe_name,
            },
            ip_address=ip_address,
        )
        db.commit()
    except Exception:
        db.rollback()
        storage.delete_object(storage_key=storage_key)
        raise
    db.refresh(media)
    return _to_media_out(media, storage=storage, settings=settings)


def submit_diamond_for_moderation(
    db: Session,
    *,
    business: BusinessAccount,
    diamond_id: uuid.UUID,
    actor: User,
    ip_address: str | None = None,
) -> DiamondOut:
    """Submit a Draft or Rejected diamond listing for admin moderation."""
    supplier_profile = require_approved_supplier_profile(db, business=business)
    diamond = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond_id, for_update=True
    )
    _ensure_diamond_editable(diamond)

    if diamond.total_price <= Decimal("0"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Listing total_price must be greater than zero before submission.",
        )

    if len(diamond.certifications) < 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one laboratory certification must be attached before submitting for moderation.",
        )

    diamond.listing_status = DiamondListingStatus.PENDING
    diamond.moderation_reason = None

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="diamond_submitted",
        entity_type="diamond",
        entity_id=diamond.id,
        details={"sku": diamond.sku},
        ip_address=ip_address,
    )
    db.commit()

    refreshed = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond.id
    )
    return _to_diamond_out(refreshed, supplier_profile)


def toggle_diamond_availability(
    db: Session,
    *,
    business: BusinessAccount,
    diamond_id: uuid.UUID,
    actor: User,
    is_available: bool,
    ip_address: str | None = None,
) -> DiamondOut:
    """Toggle a moderated listing between Published and Unavailable."""
    supplier_profile = require_approved_supplier_profile(db, business=business)
    diamond = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond_id, for_update=True
    )

    if diamond.listing_status not in (
        DiamondListingStatus.PUBLISHED,
        DiamondListingStatus.UNAVAILABLE,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only published or unavailable listings can toggle availability.",
        )

    if is_available and (diamond.quantity_available - diamond.quantity_reserved) <= 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot mark listing available when sellable stock is zero.",
        )

    diamond.is_available = is_available
    diamond.listing_status = (
        DiamondListingStatus.PUBLISHED
        if is_available
        else DiamondListingStatus.UNAVAILABLE
    )

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="diamond_availability_changed",
        entity_type="diamond",
        entity_id=diamond.id,
        details={"is_available": is_available, "listing_status": diamond.listing_status.value},
        ip_address=ip_address,
    )
    db.commit()

    refreshed = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond.id
    )
    return _to_diamond_out(refreshed, supplier_profile)


def list_supplier_diamonds(
    db: Session,
    *,
    business: BusinessAccount,
    listing_status: DiamondListingStatus | None = None,
    origin_type: DiamondOrigin | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> DiamondListResponse:
    """List diamonds owned by a supplier business (requires Approved supplier)."""
    supplier_profile = require_approved_supplier_profile(db, business=business)

    stmt = (
        select(Diamond)
        .options(
            selectinload(Diamond.certifications),
            selectinload(Diamond.media),
        )
        .where(Diamond.supplier_profile_id == supplier_profile.id)
    )
    count_stmt = select(func.count(Diamond.id)).where(
        Diamond.supplier_profile_id == supplier_profile.id
    )

    if listing_status is not None:
        stmt = stmt.where(Diamond.listing_status == listing_status)
        count_stmt = count_stmt.where(Diamond.listing_status == listing_status)

    if origin_type is not None:
        stmt = stmt.where(Diamond.origin_type == origin_type)
        count_stmt = count_stmt.where(Diamond.origin_type == origin_type)

    if q and q.strip():
        term = _escape_like_term(q)
        search_clause = or_(
            Diamond.title.ilike(term, escape="\\"),
            Diamond.sku.ilike(term, escape="\\"),
        )
        stmt = stmt.where(search_clause)
        count_stmt = count_stmt.where(search_clause)

    total = int(db.scalar(count_stmt) or 0)
    total_pages = max(1, math.ceil(total / page_size))

    rows = db.scalars(
        stmt.order_by(Diamond.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return DiamondListResponse(
        items=[_to_diamond_out(d, supplier_profile) for d in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_supplier_diamond_detail(
    db: Session,
    *,
    business: BusinessAccount,
    diamond_id: uuid.UUID,
) -> DiamondOut:
    """Return a single diamond owned by the supplier business (metadata only)."""
    supplier_profile = require_approved_supplier_profile(db, business=business)
    diamond = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond_id
    )
    return _to_diamond_out(diamond, supplier_profile)


def get_supplier_diamond_media_signed_url(
    db: Session,
    *,
    business: BusinessAccount,
    diamond_id: uuid.UUID,
    media_id: uuid.UUID,
    storage: S3StorageService,
    settings: Settings,
) -> SignedAssetUrlResponse:
    """Issue short-lived presigned URL for an approved supplier's own diamond media."""
    supplier_profile = require_approved_supplier_profile(db, business=business)
    _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond_id
    )
    media = db.scalar(
        select(DiamondMedia).where(
            DiamondMedia.id == media_id,
            DiamondMedia.diamond_id == diamond_id,
        )
    )
    if media is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond media not found.",
        )
    url = storage.generate_presigned_download_url(
        storage_key=media.storage_key,
        filename=media.original_filename,
        content_type=media.mime_type,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
    )
    return SignedAssetUrlResponse(
        url=url,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
        filename=media.original_filename,
        mime_type=media.mime_type,
    )


def get_supplier_diamond_cert_signed_url(
    db: Session,
    *,
    business: BusinessAccount,
    diamond_id: uuid.UUID,
    cert_id: uuid.UUID,
    storage: S3StorageService,
    settings: Settings,
) -> SignedAssetUrlResponse:
    """Issue short-lived presigned URL for an approved supplier's own certificate file."""
    supplier_profile = require_approved_supplier_profile(db, business=business)
    _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond_id
    )
    cert = db.scalar(
        select(DiamondCertification).where(
            DiamondCertification.id == cert_id,
            DiamondCertification.diamond_id == diamond_id,
        )
    )
    if cert is None or not cert.certificate_storage_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond certification file not found.",
        )
    url = storage.generate_presigned_download_url(
        storage_key=cert.certificate_storage_key,
        filename=cert.certificate_filename or "certificate.pdf",
        content_type=cert.certificate_mime_type or "application/pdf",
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
    )
    return SignedAssetUrlResponse(
        url=url,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
        filename=cert.certificate_filename or "certificate.pdf",
        mime_type=cert.certificate_mime_type or "application/pdf",
    )


def delete_diamond_media(
    db: Session,
    *,
    business: BusinessAccount,
    diamond_id: uuid.UUID,
    media_id: uuid.UUID,
    actor: User,
    storage: S3StorageService,
    ip_address: str | None = None,
) -> tuple[DiamondAssetDeleteResponse, int]:
    """Delete a Draft/Rejected diamond media item (DB commit before storage cleanup)."""
    supplier_profile = require_approved_supplier_profile(db, business=business)
    diamond = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond_id
    )
    _ensure_diamond_editable(diamond)

    media = db.scalar(
        select(DiamondMedia).where(
            DiamondMedia.id == media_id,
            DiamondMedia.diamond_id == diamond.id,
        )
    )
    if media is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond media not found.",
        )

    asset_id = media.id
    storage_key = media.storage_key
    filename = media.original_filename

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="diamond_media_deleted",
        entity_type="diamond",
        entity_id=diamond.id,
        details={"media_id": str(asset_id), "filename": filename},
        ip_address=ip_address,
    )
    db.delete(media)
    db.commit()

    return _safe_delete_storage_after_commit(
        db,
        asset_type="media",
        asset_id=asset_id,
        diamond_id=diamond.id,
        storage_key=storage_key,
        actor_id=actor.id,
        storage=storage,
        ip_address=ip_address,
    )


def delete_diamond_certification(
    db: Session,
    *,
    business: BusinessAccount,
    diamond_id: uuid.UUID,
    cert_id: uuid.UUID,
    actor: User,
    storage: S3StorageService,
    ip_address: str | None = None,
) -> tuple[DiamondAssetDeleteResponse, int]:
    """Delete a Draft/Rejected diamond certification (DB commit before storage cleanup)."""
    supplier_profile = require_approved_supplier_profile(db, business=business)
    diamond = _get_supplier_diamond(
        db, supplier_profile_id=supplier_profile.id, diamond_id=diamond_id
    )
    _ensure_diamond_editable(diamond)

    cert = db.scalar(
        select(DiamondCertification).where(
            DiamondCertification.id == cert_id,
            DiamondCertification.diamond_id == diamond.id,
        )
    )
    if cert is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond certification not found.",
        )

    asset_id = cert.id
    storage_key = cert.certificate_storage_key
    lab = cert.lab_name.value
    cert_no = cert.certificate_number

    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="diamond_certification_deleted",
        entity_type="diamond",
        entity_id=diamond.id,
        details={"certification_id": str(asset_id), "lab": lab, "certificate_number": cert_no},
        ip_address=ip_address,
    )
    db.delete(cert)
    db.commit()

    return _safe_delete_storage_after_commit(
        db,
        asset_type="certification",
        asset_id=asset_id,
        diamond_id=diamond.id,
        storage_key=storage_key,
        actor_id=actor.id,
        storage=storage,
        ip_address=ip_address,
    )


ALLOWED_MODERATION_TRANSITIONS: dict[
    DiamondListingStatus, set[DiamondListingStatus]
] = {
    DiamondListingStatus.PENDING: {
        DiamondListingStatus.PUBLISHED,
        DiamondListingStatus.REJECTED,
        DiamondListingStatus.UNAVAILABLE,
    },
    DiamondListingStatus.PUBLISHED: {
        DiamondListingStatus.UNAVAILABLE,
        DiamondListingStatus.REJECTED,
    },
    DiamondListingStatus.UNAVAILABLE: {
        DiamondListingStatus.PUBLISHED,
        DiamondListingStatus.REJECTED,
    },
}


def list_diamonds_for_admin(
    db: Session,
    *,
    listing_status: DiamondListingStatus | None = None,
    origin_type: DiamondOrigin | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> DiamondListResponse:
    """List diamond listings for admin moderation."""
    stmt = (
        select(Diamond, SupplierProfile)
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .options(
            selectinload(Diamond.certifications),
            selectinload(Diamond.media),
        )
    )
    count_stmt = select(func.count(Diamond.id)).join(
        SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id
    )

    if listing_status is not None:
        stmt = stmt.where(Diamond.listing_status == listing_status)
        count_stmt = count_stmt.where(Diamond.listing_status == listing_status)

    if origin_type is not None:
        stmt = stmt.where(Diamond.origin_type == origin_type)
        count_stmt = count_stmt.where(Diamond.origin_type == origin_type)

    if q and q.strip():
        term = _escape_like_term(q)
        cert_match = exists(
            select(DiamondCertification.id).where(
                DiamondCertification.diamond_id == Diamond.id,
                DiamondCertification.certificate_number.ilike(term, escape="\\"),
            )
        )
        search_clause = or_(
            Diamond.title.ilike(term, escape="\\"),
            Diamond.sku.ilike(term, escape="\\"),
            SupplierProfile.display_name.ilike(term, escape="\\"),
            cert_match,
        )
        stmt = stmt.where(search_clause)
        count_stmt = count_stmt.where(search_clause)

    total = int(db.scalar(count_stmt) or 0)
    total_pages = max(1, math.ceil(total / page_size))

    rows = db.execute(
        stmt.order_by(Diamond.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return DiamondListResponse(
        items=[_to_diamond_out(d, sp) for d, sp in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_admin_diamond_media_signed_url(
    db: Session,
    *,
    diamond_id: uuid.UUID,
    media_id: uuid.UUID,
    storage: S3StorageService,
    settings: Settings,
) -> SignedAssetUrlResponse:
    """Issue short-lived presigned URL for admin review of any diamond's media."""
    media = db.scalar(
        select(DiamondMedia).where(
            DiamondMedia.id == media_id,
            DiamondMedia.diamond_id == diamond_id,
        )
    )
    if media is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond media not found.",
        )
    url = storage.generate_presigned_download_url(
        storage_key=media.storage_key,
        filename=media.original_filename,
        content_type=media.mime_type,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
    )
    return SignedAssetUrlResponse(
        url=url,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
        filename=media.original_filename,
        mime_type=media.mime_type,
    )


def get_admin_diamond_cert_signed_url(
    db: Session,
    *,
    diamond_id: uuid.UUID,
    cert_id: uuid.UUID,
    storage: S3StorageService,
    settings: Settings,
) -> SignedAssetUrlResponse:
    """Issue short-lived presigned URL for admin review of any diamond certificate file."""
    cert = db.scalar(
        select(DiamondCertification).where(
            DiamondCertification.id == cert_id,
            DiamondCertification.diamond_id == diamond_id,
        )
    )
    if cert is None or not cert.certificate_storage_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond certification file not found.",
        )
    url = storage.generate_presigned_download_url(
        storage_key=cert.certificate_storage_key,
        filename=cert.certificate_filename or "certificate.pdf",
        content_type=cert.certificate_mime_type or "application/pdf",
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
    )
    return SignedAssetUrlResponse(
        url=url,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
        filename=cert.certificate_filename or "certificate.pdf",
        mime_type=cert.certificate_mime_type or "application/pdf",
    )


def get_diamond_admin_detail(
    db: Session,
    *,
    diamond_id: uuid.UUID,
    storage: S3StorageService | None = None,
    settings: Settings | None = None,
) -> DiamondAdminDetailOut:
    """Return full diamond listing + audit history for admin review."""
    row = db.execute(
        select(Diamond, SupplierProfile)
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .options(
            selectinload(Diamond.certifications),
            selectinload(Diamond.media),
        )
        .where(Diamond.id == diamond_id)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond listing not found.",
        )

    diamond, supplier_profile = row
    logs = list_entity_audit_logs(db, entity_type="diamond", entity_id=diamond.id)
    actor_ids = {log.actor_user_id for log in logs if log.actor_user_id is not None}
    actor_emails: dict[uuid.UUID, str] = {}
    if actor_ids:
        actor_emails = dict(
            db.execute(select(User.id, User.email).where(User.id.in_(actor_ids))).all()
        )

    return DiamondAdminDetailOut(
        diamond=_to_diamond_out(diamond, supplier_profile, storage=storage, settings=settings),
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


def moderate_diamond(
    db: Session,
    *,
    diamond_id: uuid.UUID,
    admin_user: User,
    payload: AdminDiamondModerationRequest,
    ip_address: str | None = None,
) -> DiamondAdminDetailOut:
    """Admin moderation decision to publish, reject, or mark unavailable."""
    row = db.execute(
        select(Diamond, SupplierProfile)
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .where(Diamond.id == diamond_id)
        .with_for_update(of=Diamond)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond listing not found.",
        )
    diamond, supplier_profile = row

    target = DiamondListingStatus(payload.decision)

    if diamond.listing_status == DiamondListingStatus.DRAFT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Draft listings must be submitted by the supplier before moderation.",
        )

    if diamond.listing_status == DiamondListingStatus.REJECTED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Rejected listings must be updated and resubmitted by the supplier before moderation.",
        )

    if diamond.listing_status == target:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Diamond listing is already {target.value}.",
        )

    allowed_targets = ALLOWED_MODERATION_TRANSITIONS.get(diamond.listing_status, set())
    if target not in allowed_targets:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invalid moderation transition from {diamond.listing_status.value} to {target.value}.",
        )

    if target == DiamondListingStatus.PUBLISHED:
        if supplier_profile.verification_status != SupplierVerificationStatus.APPROVED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot publish listings belonging to an unapproved or suspended supplier.",
            )
        diamond.is_available = (diamond.quantity_available - diamond.quantity_reserved) > 0
        diamond.moderation_reason = None
        if diamond.published_at is None:
            diamond.published_at = datetime.now(UTC)
    elif target == DiamondListingStatus.REJECTED:
        diamond.is_available = False
        diamond.moderation_reason = (
            payload.moderation_reason.strip() if payload.moderation_reason else None
        )
    elif target == DiamondListingStatus.UNAVAILABLE:
        diamond.is_available = False
        diamond.moderation_reason = (
            payload.moderation_reason.strip() if payload.moderation_reason else None
        )

    diamond.listing_status = target
    diamond.moderated_by_user_id = admin_user.id
    diamond.moderated_at = datetime.now(UTC)

    record_audit_event(
        db,
        actor_user_id=admin_user.id,
        action=f"diamond_moderated_{target.value}",
        entity_type="diamond",
        entity_id=diamond.id,
        details={
            "decision": target.value,
            "moderation_reason": diamond.moderation_reason,
        },
        ip_address=ip_address,
    )
    db.commit()

    return get_diamond_admin_detail(db, diamond_id=diamond.id)


def _apply_catalogue_filters(
    stmt: Select,
    *,
    q: str | None,
    origin_type: DiamondOrigin | None,
    shapes: list[DiamondShape] | None,
    min_carat: Decimal | None,
    max_carat: Decimal | None,
    colors: list[DiamondColor] | None,
    clarities: list[DiamondClarity] | None,
    cuts: list[DiamondGrade] | None,
    polishes: list[DiamondGrade] | None,
    symmetries: list[DiamondGrade] | None,
    fluorescences: list[DiamondFluorescence] | None,
    labs: list[LabName] | None,
    min_price: Decimal | None,
    max_price: Decimal | None,
) -> Select:
    if q and q.strip():
        term = _escape_like_term(q)
        cert_match = exists(
            select(DiamondCertification.id).where(
                DiamondCertification.diamond_id == Diamond.id,
                DiamondCertification.certificate_number.ilike(term, escape="\\"),
            )
        )
        stmt = stmt.where(
            or_(
                Diamond.title.ilike(term, escape="\\"),
                Diamond.sku.ilike(term, escape="\\"),
                SupplierProfile.display_name.ilike(term, escape="\\"),
                cert_match,
            )
        )
    if origin_type is not None:
        stmt = stmt.where(Diamond.origin_type == origin_type)
    if shapes:
        stmt = stmt.where(Diamond.shape.in_(shapes))
    if min_carat is not None:
        stmt = stmt.where(Diamond.carat >= min_carat)
    if max_carat is not None:
        stmt = stmt.where(Diamond.carat <= max_carat)
    if colors:
        stmt = stmt.where(Diamond.color.in_(colors))
    if clarities:
        stmt = stmt.where(Diamond.clarity.in_(clarities))
    if cuts:
        stmt = stmt.where(Diamond.cut.in_(cuts))
    if polishes:
        stmt = stmt.where(Diamond.polish.in_(polishes))
    if symmetries:
        stmt = stmt.where(Diamond.symmetry.in_(symmetries))
    if fluorescences:
        stmt = stmt.where(Diamond.fluorescence.in_(fluorescences))
    if labs:
        stmt = stmt.where(
            exists(
                select(DiamondCertification.id).where(
                    DiamondCertification.diamond_id == Diamond.id,
                    DiamondCertification.lab_name.in_(labs),
                )
            )
        )
    if min_price is not None:
        stmt = stmt.where(Diamond.total_price >= min_price)
    if max_price is not None:
        stmt = stmt.where(Diamond.total_price <= max_price)
    return stmt


def search_public_catalogue(
    db: Session,
    *,
    settings: Settings,
    storage: S3StorageService | None = None,
    q: str | None = None,
    origin_type: DiamondOrigin | None = None,
    shapes: list[DiamondShape] | None = None,
    min_carat: Decimal | None = None,
    max_carat: Decimal | None = None,
    colors: list[DiamondColor] | None = None,
    clarities: list[DiamondClarity] | None = None,
    cuts: list[DiamondGrade] | None = None,
    polishes: list[DiamondGrade] | None = None,
    symmetries: list[DiamondGrade] | None = None,
    fluorescences: list[DiamondFluorescence] | None = None,
    labs: list[LabName] | None = None,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
    sort_by: str = "newest",
    page: int = 1,
    page_size: int = 20,
    include_demo: bool = False,
) -> PublicDiamondListResponse:
    """Search published diamonds belonging to approved suppliers."""
    base_conditions = [
        Diamond.listing_status == DiamondListingStatus.PUBLISHED,
        Diamond.is_available.is_(True),
        (Diamond.quantity_available - Diamond.quantity_reserved) > 0,
        SupplierProfile.verification_status == SupplierVerificationStatus.APPROVED,
        BusinessAccount.is_active.is_(True),
    ]
    # Strictly isolate demo records from production inventory.
    if settings.APP_ENV.lower() == "production" or not include_demo:
        base_conditions.append(Diamond.is_demo.is_(False))

    stmt = (
        select(Diamond, SupplierProfile)
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .options(
            selectinload(Diamond.certifications),
            selectinload(Diamond.media),
        )
        .where(*base_conditions)
    )
    count_stmt = (
        select(func.count(Diamond.id))
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .where(*base_conditions)
    )

    filter_kwargs = dict(
        q=q,
        origin_type=origin_type,
        shapes=shapes,
        min_carat=min_carat,
        max_carat=max_carat,
        colors=colors,
        clarities=clarities,
        cuts=cuts,
        polishes=polishes,
        symmetries=symmetries,
        fluorescences=fluorescences,
        labs=labs,
        min_price=min_price,
        max_price=max_price,
    )
    stmt = _apply_catalogue_filters(stmt, **filter_kwargs)
    count_stmt = _apply_catalogue_filters(count_stmt, **filter_kwargs)

    sort_map = {
        "newest": Diamond.published_at.desc().nullslast(),
        "price_asc": Diamond.total_price.asc(),
        "price_desc": Diamond.total_price.desc(),
        "carat_asc": Diamond.carat.asc(),
        "carat_desc": Diamond.carat.desc(),
    }
    order_clause = sort_map.get(sort_by, Diamond.published_at.desc().nullslast())

    total = int(db.scalar(count_stmt) or 0)
    total_pages = max(1, math.ceil(total / page_size))

    rows = db.execute(
        stmt.order_by(order_clause, Diamond.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return PublicDiamondListResponse(
        items=[
            _to_public_diamond_out(d, sp, storage=storage, settings=settings)
            for d, sp in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_public_diamond(
    db: Session,
    *,
    diamond_id: uuid.UUID,
    settings: Settings,
    storage: S3StorageService | None = None,
    include_demo: bool = False,
) -> PublicDiamondOut:
    """Fetch a single published diamond from an approved supplier."""
    conditions = [
        Diamond.id == diamond_id,
        Diamond.listing_status == DiamondListingStatus.PUBLISHED,
        Diamond.is_available.is_(True),
        (Diamond.quantity_available - Diamond.quantity_reserved) > 0,
        SupplierProfile.verification_status == SupplierVerificationStatus.APPROVED,
        BusinessAccount.is_active.is_(True),
    ]
    if settings.APP_ENV.lower() == "production" or not include_demo:
        conditions.append(Diamond.is_demo.is_(False))

    row = db.execute(
        select(Diamond, SupplierProfile)
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .options(
            selectinload(Diamond.certifications),
            selectinload(Diamond.media),
        )
        .where(*conditions)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond listing not found or unavailable.",
        )

    diamond, supplier_profile = row
    return _to_public_diamond_out(
        diamond, supplier_profile, storage=storage, settings=settings
    )


def get_diamond_media_signed_url(
    db: Session,
    *,
    diamond_id: uuid.UUID,
    media_id: uuid.UUID,
    storage: S3StorageService,
    settings: Settings,
    include_demo: bool = False,
) -> SignedAssetUrlResponse:
    """Return a short-lived presigned URL for a published diamond's media asset."""
    conditions = [
        DiamondMedia.id == media_id,
        DiamondMedia.diamond_id == diamond_id,
        Diamond.listing_status == DiamondListingStatus.PUBLISHED,
        Diamond.is_available.is_(True),
        (Diamond.quantity_available - Diamond.quantity_reserved) > 0,
        SupplierProfile.verification_status == SupplierVerificationStatus.APPROVED,
        BusinessAccount.is_active.is_(True),
    ]
    if settings.APP_ENV.lower() == "production" or not include_demo:
        conditions.append(Diamond.is_demo.is_(False))

    row = db.execute(
        select(DiamondMedia, Diamond, SupplierProfile)
        .join(Diamond, Diamond.id == DiamondMedia.diamond_id)
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .where(*conditions)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond media not found.",
        )
    media, _, _ = row
    url = storage.generate_presigned_download_url(
        storage_key=media.storage_key,
        filename=media.original_filename,
        content_type=media.mime_type,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
    )
    return SignedAssetUrlResponse(
        url=url,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
        filename=media.original_filename,
        mime_type=media.mime_type,
    )


def get_diamond_cert_signed_url(
    db: Session,
    *,
    diamond_id: uuid.UUID,
    cert_id: uuid.UUID,
    storage: S3StorageService,
    settings: Settings,
    include_demo: bool = False,
) -> SignedAssetUrlResponse:
    """Return a short-lived presigned URL for a published diamond's certificate file."""
    conditions = [
        DiamondCertification.id == cert_id,
        DiamondCertification.diamond_id == diamond_id,
        Diamond.listing_status == DiamondListingStatus.PUBLISHED,
        Diamond.is_available.is_(True),
        (Diamond.quantity_available - Diamond.quantity_reserved) > 0,
        SupplierProfile.verification_status == SupplierVerificationStatus.APPROVED,
        BusinessAccount.is_active.is_(True),
    ]
    if settings.APP_ENV.lower() == "production" or not include_demo:
        conditions.append(Diamond.is_demo.is_(False))

    row = db.execute(
        select(DiamondCertification, Diamond, SupplierProfile)
        .join(Diamond, Diamond.id == DiamondCertification.diamond_id)
        .join(SupplierProfile, SupplierProfile.id == Diamond.supplier_profile_id)
        .join(BusinessAccount, BusinessAccount.id == SupplierProfile.business_account_id)
        .where(*conditions)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Diamond certification not found.",
        )
    cert, _, _ = row
    if not cert.certificate_storage_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No digital certificate file uploaded for this certification.",
        )
    url = storage.generate_presigned_download_url(
        storage_key=cert.certificate_storage_key,
        filename=cert.certificate_filename or "certificate.pdf",
        content_type=cert.certificate_mime_type or "application/pdf",
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
    )
    return SignedAssetUrlResponse(
        url=url,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
        filename=cert.certificate_filename or "certificate.pdf",
        mime_type=cert.certificate_mime_type or "application/pdf",
    )
