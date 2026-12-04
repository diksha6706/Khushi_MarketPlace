"""Authentication, RBAC, and business-membership authorization dependencies."""

import hmac
import uuid

from fastapi import Depends, HTTPException, Path, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import decode_access_token, password_version_digest
from app.models.business import (
    BusinessAccount,
    BusinessMembership,
    BusinessMembershipRole,
    MembershipStatus,
)
from app.models.user import PlatformRole, User, UserStatus

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    """Validate Bearer JWT access token and return the active User."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = decode_access_token(credentials.credentials, settings)
        user_id = uuid.UUID(payload["sub"])
    except (ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.status != UserStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Account is {user.status.value}.",
        )

    token_pwv = payload.get("pwv")
    if token_pwv is not None:
        current_pwv = password_version_digest(user.password_hash)
        if not hmac.compare_digest(str(token_pwv), current_pwv):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session invalidated after password change. Please sign in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    return user


def require_roles(*allowed_roles: PlatformRole):
    """Dependency factory enforcing top-level platform role permissions."""

    def _role_guard(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient platform permissions for this action.",
            )
        return current_user

    return _role_guard


def get_active_business_and_membership(
    business_id: uuid.UUID = Path(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> tuple[BusinessAccount, BusinessMembership]:
    """Load business account and verify the current user holds an active membership."""
    business = db.get(BusinessAccount, business_id)
    if business is None or not business.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business account not found.",
        )

    membership = db.scalar(
        select(BusinessMembership).where(
            BusinessMembership.business_account_id == business_id,
            BusinessMembership.user_id == current_user.id,
            BusinessMembership.status == MembershipStatus.ACTIVE,
        )
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have an active membership in this business account.",
        )

    return business, membership


def require_business_roles(*allowed_member_roles: BusinessMembershipRole):
    """Dependency factory enforcing business membership roles (e.g., Owner only)."""

    def _business_role_guard(
        context: tuple[BusinessAccount, BusinessMembership] = Depends(
            get_active_business_and_membership
        ),
    ) -> tuple[BusinessAccount, BusinessMembership]:
        business, membership = context
        if membership.member_role not in allowed_member_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient business membership permissions for this action.",
            )
        return business, membership

    return _business_role_guard
