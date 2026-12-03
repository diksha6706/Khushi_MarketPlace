"""Buyer and approved-supplier diamond enquiry and quotation endpoints."""

import uuid

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_business_roles
from app.core.database import get_db
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
)
from app.models.enquiry import EnquiryStatus
from app.models.user import User
from app.schemas.enquiry import (
    BuyerQuoteResponseRequest,
    EnquiryCloseRequest,
    EnquiryCreateRequest,
    EnquiryDetailOut,
    EnquiryListResponse,
    QuotationCreateRequest,
)
from app.services import enquiry_service

router = APIRouter(tags=["enquiries"])


# --- Buyer / Customer Enquiry Endpoints ---


@router.post(
    "/enquiries",
    response_model=EnquiryDetailOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a diamond enquiry as an individual collector or approved B2B buyer",
)
def create_enquiry(
    payload: EnquiryCreateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EnquiryDetailOut:
    return enquiry_service.create_buyer_enquiry(
        db,
        buyer_user=current_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


@router.get(
    "/enquiries",
    response_model=EnquiryListResponse,
    summary="List buyer enquiries (personal and active approved B2B organizations)",
)
def list_buyer_enquiries(
    status_filter: EnquiryStatus | None = Query(default=None, alias="status"),
    buyer_business_id: uuid.UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EnquiryListResponse:
    return enquiry_service.list_buyer_enquiries(
        db,
        buyer_user=current_user,
        status_filter=status_filter,
        buyer_business_id=buyer_business_id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/enquiries/{enquiry_id}",
    response_model=EnquiryDetailOut,
    summary="View buyer enquiry details and quotation history",
)
def get_buyer_enquiry(
    enquiry_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EnquiryDetailOut:
    return enquiry_service.get_buyer_enquiry_detail(
        db, enquiry_id=enquiry_id, buyer_user=current_user
    )


@router.post(
    "/enquiries/{enquiry_id}/respond",
    response_model=EnquiryDetailOut,
    summary="Accept or decline the active supplier quotation",
)
def respond_to_quotation(
    enquiry_id: uuid.UUID,
    payload: BuyerQuoteResponseRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EnquiryDetailOut:
    return enquiry_service.respond_to_quotation(
        db,
        enquiry_id=enquiry_id,
        buyer_user=current_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


@router.post(
    "/enquiries/{enquiry_id}/close",
    response_model=EnquiryDetailOut,
    summary="Close an open, quoted, declined, or expired enquiry as the buyer",
)
def close_buyer_enquiry(
    enquiry_id: uuid.UUID,
    payload: EnquiryCloseRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EnquiryDetailOut:
    return enquiry_service.close_enquiry_by_buyer(
        db,
        enquiry_id=enquiry_id,
        buyer_user=current_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


# --- Supplier Enquiry & Quotation Management ---


@router.get(
    "/suppliers/businesses/{business_id}/enquiries",
    response_model=EnquiryListResponse,
    summary="List enquiries received for an approved supplier's diamonds",
)
def list_supplier_enquiries(
    status_filter: EnquiryStatus | None = Query(default=None, alias="status"),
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
) -> EnquiryListResponse:
    business, _ = context
    return enquiry_service.list_supplier_enquiries(
        db,
        business=business,
        status_filter=status_filter,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/suppliers/businesses/{business_id}/enquiries/{enquiry_id}",
    response_model=EnquiryDetailOut,
    summary="Inspect a single diamond enquiry and quotation history for a supplier",
)
def get_supplier_enquiry(
    enquiry_id: uuid.UUID,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
            BusinessMembershipRole.BUYER,
        )
    ),
    db: Session = Depends(get_db),
) -> EnquiryDetailOut:
    business, _ = context
    return enquiry_service.get_supplier_enquiry_detail(
        db, business=business, enquiry_id=enquiry_id
    )


@router.post(
    "/suppliers/businesses/{business_id}/enquiries/{enquiry_id}/quotations",
    response_model=EnquiryDetailOut,
    status_code=status.HTTP_201_CREATED,
    summary="Issue or revise a quotation for a supplier diamond enquiry (Owner or Manager)",
)
def issue_supplier_quotation(
    enquiry_id: uuid.UUID,
    payload: QuotationCreateRequest,
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EnquiryDetailOut:
    business, _ = context
    return enquiry_service.create_or_revise_quotation(
        db,
        business=business,
        enquiry_id=enquiry_id,
        actor=current_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


@router.post(
    "/suppliers/businesses/{business_id}/enquiries/{enquiry_id}/close",
    response_model=EnquiryDetailOut,
    summary="Close an enquiry as the supplier (Owner or Manager)",
)
def close_supplier_enquiry(
    enquiry_id: uuid.UUID,
    payload: EnquiryCloseRequest,
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> EnquiryDetailOut:
    business, _ = context
    return enquiry_service.close_enquiry_by_supplier(
        db,
        business=business,
        enquiry_id=enquiry_id,
        actor=current_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )
