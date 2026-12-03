"""Diamond catalogue public search and approved-supplier inventory endpoints."""

from decimal import Decimal
import uuid

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    require_business_roles,
)
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.storage import (
    S3StorageService,
    get_optional_storage_service,
    get_storage_service,
    read_bounded_upload_bytes,
)
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
)
from app.models.diamond import (
    DiamondClarity,
    DiamondColor,
    DiamondFluorescence,
    DiamondGrade,
    DiamondListingStatus,
    DiamondMediaType,
    DiamondOrigin,
    DiamondShape,
    LabName,
)
from app.models.user import User
from app.schemas.diamond import (
    DiamondAssetDeleteResponse,
    DiamondAvailabilityRequest,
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
from app.services import diamond_service

router = APIRouter(tags=["diamonds"])


# --- Public Diamond Catalogue ---


@router.get(
    "/diamonds",
    response_model=PublicDiamondListResponse,
    summary="Search, filter, sort, and paginate published diamonds",
)
def search_catalogue(
    q: str | None = Query(default=None, max_length=120),
    origin_type: DiamondOrigin | None = Query(default=None),
    shape: list[DiamondShape] | None = Query(default=None),
    min_carat: Decimal | None = Query(default=None, gt=0),
    max_carat: Decimal | None = Query(default=None, gt=0),
    color: list[DiamondColor] | None = Query(default=None),
    clarity: list[DiamondClarity] | None = Query(default=None),
    cut: list[DiamondGrade] | None = Query(default=None),
    polish: list[DiamondGrade] | None = Query(default=None),
    symmetry: list[DiamondGrade] | None = Query(default=None),
    fluorescence: list[DiamondFluorescence] | None = Query(default=None),
    lab_name: list[LabName] | None = Query(default=None),
    min_price: Decimal | None = Query(default=None, gt=0),
    max_price: Decimal | None = Query(default=None, gt=0),
    sort_by: str = Query(
        default="newest",
        pattern="^(newest|price_asc|price_desc|carat_asc|carat_desc)$",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    include_demo: bool = Query(default=False),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: S3StorageService | None = Depends(get_optional_storage_service),
) -> PublicDiamondListResponse:
    """Public catalogue returning only Published stones from Approved suppliers."""
    if min_carat is not None and max_carat is not None and min_carat > max_carat:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="min_carat cannot exceed max_carat.",
        )
    if min_price is not None and max_price is not None and min_price > max_price:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="min_price cannot exceed max_price.",
        )
    return diamond_service.search_public_catalogue(
        db,
        settings=settings,
        storage=storage,
        q=q,
        origin_type=origin_type,
        shapes=shape,
        min_carat=min_carat,
        max_carat=max_carat,
        colors=color,
        clarities=clarity,
        cuts=cut,
        polishes=polish,
        symmetries=symmetry,
        fluorescences=fluorescence,
        labs=lab_name,
        min_price=min_price,
        max_price=max_price,
        sort_by=sort_by,
        page=page,
        page_size=page_size,
        include_demo=include_demo,
    )


@router.get(
    "/diamonds/{diamond_id}",
    response_model=PublicDiamondOut,
    summary="View a published diamond with specifications, certifications, and media",
)
def get_catalogue_diamond(
    diamond_id: uuid.UUID,
    include_demo: bool = Query(default=False),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: S3StorageService | None = Depends(get_optional_storage_service),
) -> PublicDiamondOut:
    """Fetch a single published diamond from an approved supplier."""
    return diamond_service.get_public_diamond(
        db,
        diamond_id=diamond_id,
        settings=settings,
        storage=storage,
        include_demo=include_demo,
    )


@router.get(
    "/diamonds/{diamond_id}/media/{media_id}/url",
    response_model=SignedAssetUrlResponse,
    summary="Get presigned URL for a published diamond image or video",
)
def get_media_url(
    diamond_id: uuid.UUID,
    media_id: uuid.UUID,
    include_demo: bool = Query(default=False),
    db: Session = Depends(get_db),
    storage: S3StorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> SignedAssetUrlResponse:
    return diamond_service.get_diamond_media_signed_url(
        db,
        diamond_id=diamond_id,
        media_id=media_id,
        storage=storage,
        settings=settings,
        include_demo=include_demo,
    )


@router.get(
    "/diamonds/{diamond_id}/certifications/{cert_id}/url",
    response_model=SignedAssetUrlResponse,
    summary="Get presigned URL for a published diamond's laboratory certificate file",
)
def get_cert_url(
    diamond_id: uuid.UUID,
    cert_id: uuid.UUID,
    include_demo: bool = Query(default=False),
    db: Session = Depends(get_db),
    storage: S3StorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> SignedAssetUrlResponse:
    return diamond_service.get_diamond_cert_signed_url(
        db,
        diamond_id=diamond_id,
        cert_id=cert_id,
        storage=storage,
        settings=settings,
        include_demo=include_demo,
    )


# --- Verified Supplier Inventory Management ---


@router.post(
    "/suppliers/businesses/{business_id}/diamonds",
    response_model=DiamondOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a Draft diamond listing (Approved supplier Owner or Manager only)",
)
def create_supplier_diamond(
    payload: DiamondCreateRequest,
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DiamondOut:
    business, _ = context
    return diamond_service.create_diamond(
        db,
        business=business,
        actor=current_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


@router.get(
    "/suppliers/businesses/{business_id}/diamonds",
    response_model=DiamondListResponse,
    summary="List diamonds belonging to an approved supplier",
)
def list_supplier_inventory(
    listing_status: DiamondListingStatus | None = Query(default=None),
    origin_type: DiamondOrigin | None = Query(default=None),
    q: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
            BusinessMembershipRole.BUYER,
        )
    ),
    db: Session = Depends(get_db),
) -> DiamondListResponse:
    business, _ = context
    return diamond_service.list_supplier_diamonds(
        db,
        business=business,
        listing_status=listing_status,
        origin_type=origin_type,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/suppliers/businesses/{business_id}/diamonds/{diamond_id}",
    response_model=DiamondOut,
    summary="Get a single diamond belonging to an approved supplier",
)
def get_supplier_diamond(
    diamond_id: uuid.UUID,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
            BusinessMembershipRole.BUYER,
        )
    ),
    db: Session = Depends(get_db),
) -> DiamondOut:
    business, _ = context
    return diamond_service.get_supplier_diamond_detail(
        db,
        business=business,
        diamond_id=diamond_id,
    )


@router.get(
    "/suppliers/businesses/{business_id}/diamonds/{diamond_id}/media/{media_id}/url",
    response_model=SignedAssetUrlResponse,
    summary="Get signed URL for a supplier's own diamond media (Owner or Manager)",
)
def get_supplier_media_url(
    diamond_id: uuid.UUID,
    media_id: uuid.UUID,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    db: Session = Depends(get_db),
    storage: S3StorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> SignedAssetUrlResponse:
    business, _ = context
    return diamond_service.get_supplier_diamond_media_signed_url(
        db,
        business=business,
        diamond_id=diamond_id,
        media_id=media_id,
        storage=storage,
        settings=settings,
    )


@router.get(
    "/suppliers/businesses/{business_id}/diamonds/{diamond_id}/certifications/{cert_id}/url",
    response_model=SignedAssetUrlResponse,
    summary="Get signed URL for a supplier's own private certificate file (Owner or Manager)",
)
def get_supplier_cert_url(
    diamond_id: uuid.UUID,
    cert_id: uuid.UUID,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    db: Session = Depends(get_db),
    storage: S3StorageService = Depends(get_storage_service),
    settings: Settings = Depends(get_settings),
) -> SignedAssetUrlResponse:
    business, _ = context
    return diamond_service.get_supplier_diamond_cert_signed_url(
        db,
        business=business,
        diamond_id=diamond_id,
        cert_id=cert_id,
        storage=storage,
        settings=settings,
    )


@router.delete(
    "/suppliers/businesses/{business_id}/diamonds/{diamond_id}/media/{media_id}",
    response_model=DiamondAssetDeleteResponse,
    summary="Delete a Draft or Rejected diamond media item (Owner or Manager)",
)
def delete_supplier_media(
    diamond_id: uuid.UUID,
    media_id: uuid.UUID,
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
    business, _ = context
    result, http_status = diamond_service.delete_diamond_media(
        db,
        business=business,
        diamond_id=diamond_id,
        media_id=media_id,
        actor=current_user,
        storage=storage,
        ip_address=request.client.host if request.client else None,
    )
    return JSONResponse(status_code=http_status, content=result.model_dump(mode="json"))


@router.delete(
    "/suppliers/businesses/{business_id}/diamonds/{diamond_id}/certifications/{cert_id}",
    response_model=DiamondAssetDeleteResponse,
    summary="Delete a Draft or Rejected diamond certification (Owner or Manager)",
)
def delete_supplier_certification(
    diamond_id: uuid.UUID,
    cert_id: uuid.UUID,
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
    business, _ = context
    result, http_status = diamond_service.delete_diamond_certification(
        db,
        business=business,
        diamond_id=diamond_id,
        cert_id=cert_id,
        actor=current_user,
        storage=storage,
        ip_address=request.client.host if request.client else None,
    )
    return JSONResponse(status_code=http_status, content=result.model_dump(mode="json"))


@router.patch(
    "/suppliers/businesses/{business_id}/diamonds/{diamond_id}",
    response_model=DiamondOut,
    summary="Update a Draft or Rejected diamond listing",
)
def update_supplier_diamond(
    diamond_id: uuid.UUID,
    payload: DiamondUpdateRequest,
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DiamondOut:
    business, _ = context
    return diamond_service.update_diamond(
        db,
        business=business,
        diamond_id=diamond_id,
        actor=current_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


@router.post(
    "/suppliers/businesses/{business_id}/diamonds/{diamond_id}/certifications",
    response_model=DiamondCertificationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Attach a laboratory certification to a diamond listing",
)
def attach_certification(
    diamond_id: uuid.UUID,
    payload: DiamondCertificationCreate,
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DiamondCertificationOut:
    business, _ = context
    return diamond_service.add_diamond_certification(
        db,
        business=business,
        diamond_id=diamond_id,
        actor=current_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


@router.post(
    "/suppliers/businesses/{business_id}/diamonds/{diamond_id}/certifications/{cert_id}/file",
    response_model=DiamondCertificationOut,
    summary="Upload a private certificate PDF/image file for a diamond certification",
)
def upload_certification_file(
    diamond_id: uuid.UUID,
    cert_id: uuid.UUID,
    request: Request,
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
) -> DiamondCertificationOut:
    business, _ = context
    content = read_bounded_upload_bytes(file, settings.MAX_DOCUMENT_SIZE_BYTES)
    return diamond_service.upload_certification_file(
        db,
        business=business,
        diamond_id=diamond_id,
        cert_id=cert_id,
        actor=current_user,
        filename=file.filename or "certificate.pdf",
        content=content,
        declared_content_type=file.content_type,
        storage=storage,
        settings=settings,
        ip_address=request.client.host if request.client else None,
    )


@router.post(
    "/suppliers/businesses/{business_id}/diamonds/{diamond_id}/media",
    response_model=DiamondMediaOut,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a diamond image or video to private MinIO/S3 storage",
)
def upload_media(
    diamond_id: uuid.UUID,
    request: Request,
    media_type: DiamondMediaType = Form(...),
    is_primary: bool = Form(default=False),
    sort_order: int = Form(default=0),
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
) -> DiamondMediaOut:
    business, _ = context
    max_bytes = (
        settings.MAX_MEDIA_IMAGE_SIZE_BYTES
        if media_type == DiamondMediaType.IMAGE
        else settings.MAX_MEDIA_VIDEO_SIZE_BYTES
    )
    content = read_bounded_upload_bytes(file, max_bytes)
    return diamond_service.upload_diamond_media(
        db,
        business=business,
        diamond_id=diamond_id,
        actor=current_user,
        media_type=media_type,
        filename=file.filename or "media",
        content=content,
        declared_content_type=file.content_type,
        is_primary=is_primary,
        sort_order=sort_order,
        storage=storage,
        settings=settings,
        ip_address=request.client.host if request.client else None,
    )


@router.post(
    "/suppliers/businesses/{business_id}/diamonds/{diamond_id}/submit",
    response_model=DiamondOut,
    summary="Submit a diamond listing for admin moderation (Pending)",
)
def submit_diamond(
    diamond_id: uuid.UUID,
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DiamondOut:
    business, _ = context
    return diamond_service.submit_diamond_for_moderation(
        db,
        business=business,
        diamond_id=diamond_id,
        actor=current_user,
        ip_address=request.client.host if request.client else None,
    )


@router.post(
    "/suppliers/businesses/{business_id}/diamonds/{diamond_id}/availability",
    response_model=DiamondOut,
    summary="Toggle a moderated diamond between Published and Unavailable",
)
def set_availability(
    diamond_id: uuid.UUID,
    payload: DiamondAvailabilityRequest,
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DiamondOut:
    business, _ = context
    return diamond_service.toggle_diamond_availability(
        db,
        business=business,
        diamond_id=diamond_id,
        actor=current_user,
        is_available=payload.is_available,
        ip_address=request.client.host if request.client else None,
    )
