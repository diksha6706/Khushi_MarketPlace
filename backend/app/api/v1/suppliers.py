"""Supplier verification profile and KYC document endpoints."""

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import JSONResponse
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
from app.models.supplier import SupplierDocumentType
from app.models.user import User
from app.schemas.supplier import (
    SupplierDetailOut,
    SupplierDocumentDeleteResponse,
    SupplierDocumentDownloadResponse,
    SupplierDocumentOut,
    SupplierProfileOut,
    SupplierProfileUpsertRequest,
)
from app.services import supplier_service

router = APIRouter(prefix="/suppliers", tags=["suppliers"])


@router.put(
    "/businesses/{business_id}/profile",
    response_model=SupplierProfileOut,
    summary="Create or update supplier verification profile (Owner or Manager)",
)
def upsert_profile(
    payload: SupplierProfileUpsertRequest,
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SupplierProfileOut:
    """Create or update supplier verification profile and credentials."""
    business, _ = context
    return supplier_service.upsert_supplier_profile(
        db,
        business=business,
        actor=current_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


@router.get(
    "/businesses/{business_id}/profile",
    response_model=SupplierDetailOut,
    summary="Get supplier verification status, KYC documents, and audit history",
)
def get_profile(
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        get_active_business_and_membership
    ),
    db: Session = Depends(get_db),
) -> SupplierDetailOut:
    """Fetch supplier profile details for an active supplier business member."""
    business, _ = context
    supplier_service.ensure_supplier_business(business)
    profile = supplier_service.get_supplier_profile_for_business(
        db, business_id=business.id
    )
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier profile has not been created yet.",
        )
    return supplier_service.get_supplier_detail(db, profile=profile)


@router.post(
    "/businesses/{business_id}/documents",
    response_model=SupplierDocumentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a supplier-specific KYC document to MinIO/S3 (Owner or Manager)",
)
def upload_kyc_document(
    request: Request,
    document_type: SupplierDocumentType = Form(...),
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
) -> SupplierDocumentOut:
    """Validate and upload a private supplier KYC document."""
    business, _ = context
    content = read_bounded_upload_bytes(file, settings.MAX_DOCUMENT_SIZE_BYTES)
    doc = supplier_service.upload_supplier_kyc_document(
        db,
        business=business,
        actor=current_user,
        document_type=document_type,
        filename=file.filename or "kyc_document",
        content=content,
        declared_content_type=file.content_type,
        storage=storage,
        settings=settings,
        ip_address=request.client.host if request.client else None,
    )
    return SupplierDocumentOut.model_validate(doc)


@router.delete(
    "/businesses/{business_id}/documents/{document_id}",
    response_model=SupplierDocumentDeleteResponse,
    summary="Delete a supplier KYC document while editable (Owner or Manager)",
)
def delete_kyc_document(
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
) -> JSONResponse:
    """Delete supplier KYC metadata first, then safely clean up private object storage."""
    business, _ = context
    result, http_status = supplier_service.delete_supplier_kyc_document(
        db,
        business=business,
        document_id=document_id,
        actor=current_user,
        storage=storage,
        ip_address=request.client.host if request.client else None,
    )
    return JSONResponse(status_code=http_status, content=result.model_dump(mode="json"))


@router.post(
    "/businesses/{business_id}/submit",
    response_model=SupplierProfileOut,
    summary="Submit supplier verification for admin approval (Owner only)",
)
def submit_verification(
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(BusinessMembershipRole.OWNER)
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SupplierProfileOut:
    """Validate supplier credentials and KYC documents and submit for review."""
    business, _ = context
    return supplier_service.submit_supplier_verification(
        db,
        business=business,
        actor=current_user,
        ip_address=request.client.host if request.client else None,
    )


@router.get(
    "/documents/{document_id}/download-url",
    response_model=SupplierDocumentDownloadResponse,
    summary="Get presigned URL for a supplier KYC document (Supplier member or Admin)",
)
def get_kyc_download_url(
    document_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: S3StorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> SupplierDocumentDownloadResponse:
    """Return a short-lived presigned URL after verifying authorization."""
    return supplier_service.get_supplier_document_download_url(
        db,
        document_id=document_id,
        actor=current_user,
        storage=storage,
        settings=settings,
        ip_address=request.client.host if request.client else None,
    )
