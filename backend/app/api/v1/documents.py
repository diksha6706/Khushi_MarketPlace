"""Secure document upload, listing, deletion, and presigned download URL endpoints."""

import uuid

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_active_business_and_membership,
    get_current_user,
    require_business_roles,
)
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.storage import (
    S3StorageService,
    get_storage_service,
    read_bounded_upload_bytes,
)
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
)
from app.models.document import DocumentType
from app.models.user import User
from app.schemas.document import DocumentDownloadUrlResponse, DocumentOut
from app.services import document_service

router = APIRouter(tags=["documents"])


@router.post(
    "/businesses/{business_id}/documents",
    response_model=DocumentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a private onboarding document to MinIO/S3 (Owner or Manager)",
)
def upload_document(
    request: Request,
    document_type: DocumentType = Form(...),
    file: UploadFile = File(...),
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: S3StorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> DocumentOut:
    """Validate and upload a business document to private S3/MinIO storage."""
    business, _ = context
    # Read bounded bytes (+1 byte to detect oversized payloads cleanly)
    content = read_bounded_upload_bytes(file, settings.MAX_DOCUMENT_SIZE_BYTES)
    doc = document_service.upload_business_document(
        db,
        business=business,
        actor=current_user,
        document_type=document_type,
        filename=file.filename or "document",
        content=content,
        declared_content_type=file.content_type,
        storage=storage,
        settings=settings,
        ip_address=request.client.host if request.client else None,
    )
    return DocumentOut.model_validate(doc)


@router.get(
    "/businesses/{business_id}/documents",
    response_model=list[DocumentOut],
    summary="List documents for a business account (active members only)",
)
def list_documents(
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    db: Session = Depends(get_db),
) -> list[DocumentOut]:
    """Return metadata for documents belonging to the business."""
    business, _ = context
    docs = document_service.list_business_documents(db, business_id=business.id)
    return [DocumentOut.model_validate(doc) for doc in docs]


@router.delete(
    "/businesses/{business_id}/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a business document while onboarding is editable (Owner or Manager)",
)
def delete_document(
    document_id: uuid.UUID,
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: S3StorageService = Depends(get_storage_service),
) -> None:
    """Remove an uploaded document from private storage and database."""
    business, _ = context
    document_service.delete_business_document(
        db,
        business=business,
        document_id=document_id,
        actor=current_user,
        storage=storage,
        ip_address=request.client.host if request.client else None,
    )


@router.get(
    "/documents/{document_id}/download-url",
    response_model=DocumentDownloadUrlResponse,
    summary="Generate a short-lived presigned URL to retrieve a private document",
)
def get_document_download_url(
    document_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: S3StorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> DocumentDownloadUrlResponse:
    """Generate a presigned GET URL if the caller is an admin or active business member."""
    return document_service.get_authorized_document_download_url(
        db,
        document_id=document_id,
        actor=current_user,
        storage=storage,
        settings=settings,
        ip_address=request.client.host if request.client else None,
    )
