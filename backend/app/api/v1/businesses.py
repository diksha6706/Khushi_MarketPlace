"""Business account, onboarding profile, and membership management endpoints."""

import uuid

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_active_business_and_membership,
    get_current_user,
    require_business_roles,
)
from app.core.database import get_db
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
)
from app.models.user import User
from app.schemas.business import (
    BusinessAccountOut,
    BusinessCreateRequest,
    BusinessMemberAddRequest,
    BusinessMemberOut,
    BusinessMemberUpdateRequest,
    BusinessOnboardingDetailOut,
    BusinessOnboardingUpdateRequest,
)
from app.services import business_service

router = APIRouter(prefix="/businesses", tags=["businesses"])


@router.post(
    "",
    response_model=BusinessAccountOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a business account and assign creator as Owner",
)
def create_business(
    payload: BusinessCreateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BusinessAccountOut:
    """Create a B2B buyer or supplier business account in draft onboarding status."""
    return business_service.create_business_account(
        db,
        creator=current_user,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


@router.get(
    "",
    response_model=list[BusinessAccountOut],
    summary="List business accounts where the caller has an active membership",
)
def list_my_businesses(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[BusinessAccountOut]:
    """Return active business accounts for the current user."""
    return business_service.list_user_businesses(db, user=current_user)


@router.get(
    "/{business_id}",
    response_model=BusinessAccountOut,
    summary="Get a business account (requires active membership)",
)
def get_business(
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        get_active_business_and_membership
    ),
) -> BusinessAccountOut:
    """Return business details for an active member."""
    business, membership = context
    return business_service._to_business_out(business, my_role=membership.member_role)


@router.get(
    "/{business_id}/onboarding",
    response_model=BusinessOnboardingDetailOut,
    summary="Get full onboarding status, documents, and audit history (active member)",
)
def get_onboarding_detail(
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        get_active_business_and_membership
    ),
    db: Session = Depends(get_db),
) -> BusinessOnboardingDetailOut:
    """Return business onboarding details, documents, and verification audit trail."""
    business, membership = context
    return business_service.get_business_onboarding_detail(
        db, business=business, my_role=membership.member_role
    )


@router.patch(
    "/{business_id}/onboarding",
    response_model=BusinessAccountOut,
    summary="Update business onboarding profile details (Owner or Manager)",
)
def update_onboarding_profile(
    payload: BusinessOnboardingUpdateRequest,
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(
            BusinessMembershipRole.OWNER,
            BusinessMembershipRole.MANAGER,
        )
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BusinessAccountOut:
    """Update business registration, tax, contact, and address details."""
    business, membership = context
    return business_service.update_business_onboarding_profile(
        db,
        business=business,
        actor=current_user,
        my_role=membership.member_role,
        payload=payload,
        ip_address=request.client.host if request.client else None,
    )


@router.post(
    "/{business_id}/onboarding/submit",
    response_model=BusinessAccountOut,
    summary="Submit business onboarding application for admin verification (Owner only)",
)
def submit_onboarding(
    request: Request,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(BusinessMembershipRole.OWNER)
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BusinessAccountOut:
    """Validate required fields and documents and submit for admin verification."""
    business, membership = context
    return business_service.submit_business_onboarding(
        db,
        business=business,
        actor=current_user,
        my_role=membership.member_role,
        ip_address=request.client.host if request.client else None,
    )


@router.get(
    "/{business_id}/members",
    response_model=list[BusinessMemberOut],
    summary="List members of a business account (active members only)",
)
def list_members(
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        get_active_business_and_membership
    ),
    db: Session = Depends(get_db),
) -> list[BusinessMemberOut]:
    """List memberships for a business account."""
    business, _ = context
    return business_service.list_business_members(db, business_id=business.id)


@router.post(
    "/{business_id}/members",
    response_model=BusinessMemberOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a registered user to a business account (Owner only)",
)
def add_member(
    payload: BusinessMemberAddRequest,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(BusinessMembershipRole.OWNER)
    ),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BusinessMemberOut:
    """Add an existing user to the business with Owner, Manager, or Buyer role."""
    business, _ = context
    return business_service.add_business_member(
        db,
        business=business,
        actor=current_user,
        payload=payload,
    )


@router.patch(
    "/{business_id}/members/{membership_id}",
    response_model=BusinessMemberOut,
    summary="Update a business member's role or status (Owner only)",
)
def update_member(
    membership_id: uuid.UUID,
    payload: BusinessMemberUpdateRequest,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(BusinessMembershipRole.OWNER)
    ),
    db: Session = Depends(get_db),
) -> BusinessMemberOut:
    """Update a member's business role or status."""
    business, _ = context
    return business_service.update_business_member(
        db,
        business_id=business.id,
        membership_id=membership_id,
        payload=payload,
    )


@router.delete(
    "/{business_id}/members/{membership_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a member from a business account (Owner only)",
)
def remove_member(
    membership_id: uuid.UUID,
    context: tuple[BusinessAccount, BusinessMembership] = Depends(
        require_business_roles(BusinessMembershipRole.OWNER)
    ),
    db: Session = Depends(get_db),
) -> None:
    """Remove a membership record from the business."""
    business, _ = context
    business_service.remove_business_member(
        db,
        business_id=business.id,
        membership_id=membership_id,
    )
