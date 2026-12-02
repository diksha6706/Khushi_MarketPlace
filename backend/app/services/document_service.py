"""Secure document upload, listing, presigned retrieval, and deletion service."""

import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.storage import S3StorageService, validate_document_bytes
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
    MembershipStatus,
    OnboardingStatus,
)
from app.models.document import Document, DocumentReviewStatus, DocumentType
from app.models.user import PlatformRole, User
from app.schemas.document import DocumentDownloadUrlResponse
from app.services.audit_service import record_audit_event


def _ensure_business_editable_for_docs(business: BusinessAccount) -> None:
    if business.onboarding_status in (
        OnboardingStatus.UNDER_REVIEW,
        OnboardingStatus.APPROVED,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Documents cannot be modified while onboarding is {business.onboarding_status.value}.",
        )


def upload_business_document(
    db: Session,
    *,
    business: BusinessAccount,
    actor: User,
    document_type: DocumentType,
    filename: str,
    content: bytes,
    declared_content_type: str | None,
    storage: S3StorageService,
    settings: Settings,
    ip_address: str | None = None,
) -> Document:
    """Validate, store privately in MinIO/S3, and persist metadata + audit entry."""
    _ensure_business_editable_for_docs(business)

    detected_mime, ext, safe_name, checksum = validate_document_bytes(
        content=content,
        filename=filename,
        declared_content_type=declared_content_type,
        max_size_bytes=settings.MAX_DOCUMENT_SIZE_BYTES,
    )

    storage_key = storage.build_storage_key(
        business_id=business.id,
        document_type=document_type.value,
        extension=ext,
    )

    storage.put_private_object(
        storage_key=storage_key,
        content=content,
        content_type=detected_mime,
    )

    try:
        doc = Document(
            business_account_id=business.id,
            uploaded_by_user_id=actor.id,
            document_type=document_type,
            storage_provider=storage.provider_name,
            bucket_name=storage.bucket_name,
            storage_key=storage_key,
            original_filename=safe_name,
            mime_type=detected_mime,
            file_size_bytes=len(content),
            sha256_checksum=checksum,
            review_status=DocumentReviewStatus.PENDING,
        )
        db.add(doc)
        db.flush()

        record_audit_event(
            db,
            actor_user_id=actor.id,
            action="document_uploaded",
            entity_type="business_account",
            entity_id=business.id,
            details={
                "document_id": str(doc.id),
                "document_type": document_type.value,
                "filename": safe_name,
                "file_size_bytes": len(content),
                "sha256_checksum": checksum,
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


def list_business_documents(
    db: Session,
    *,
    business_id: uuid.UUID,
) -> list[Document]:
    """List documents associated with a business account."""
    return list(
        db.scalars(
            select(Document)
            .where(Document.business_account_id == business_id)
            .order_by(Document.created_at.desc())
        ).all()
    )


def get_authorized_document_download_url(
    db: Session,
    *,
    document_id: uuid.UUID,
    actor: User,
    storage: S3StorageService,
    settings: Settings,
    ip_address: str | None = None,
) -> DocumentDownloadUrlResponse:
    """Verify actor permission (business member or admin) and issue a presigned GET URL."""
    doc = db.get(Document, document_id)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    if actor.role != PlatformRole.ADMIN:
        business = db.get(BusinessAccount, doc.business_account_id)
        if business is None or not business.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Business account is inactive.",
            )
        membership = db.scalar(
            select(BusinessMembership).where(
                BusinessMembership.business_account_id == doc.business_account_id,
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
                detail="You do not have permission to access this document.",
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
        action="document_download_url_issued",
        entity_type="business_account",
        entity_id=doc.business_account_id,
        details={"document_id": str(doc.id), "document_type": doc.document_type.value},
        ip_address=ip_address,
    )
    db.commit()

    return DocumentDownloadUrlResponse(
        document_id=doc.id,
        download_url=url,
        expires_in=settings.PRESIGNED_URL_EXPIRE_SECONDS,
        filename=doc.original_filename,
        mime_type=doc.mime_type,
    )


def delete_business_document(
    db: Session,
    *,
    business: BusinessAccount,
    document_id: uuid.UUID,
    actor: User,
    storage: S3StorageService,
    ip_address: str | None = None,
) -> None:
    """Delete an uploaded document from private storage and database."""
    _ensure_business_editable_for_docs(business)

    doc = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.business_account_id == business.id,
        )
    )
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found for this business.",
        )

    storage_key = doc.storage_key
    record_audit_event(
        db,
        actor_user_id=actor.id,
        action="document_deleted",
        entity_type="business_account",
        entity_id=business.id,
        details={
            "document_id": str(doc.id),
            "document_type": doc.document_type.value,
            "filename": doc.original_filename,
        },
        ip_address=ip_address,
    )
    db.delete(doc)
    db.commit()
    storage.delete_object(storage_key=storage_key)
