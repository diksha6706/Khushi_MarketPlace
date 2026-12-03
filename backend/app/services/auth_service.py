"""Authentication, session management, and refresh token rotation service."""

import math
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    password_needs_rehash,
    verify_password,
)
from app.models.user import PlatformRole, RefreshToken, User, UserStatus
from app.schemas.auth import AdminUserListResponse, RegisterRequest, UserPublic


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def normalize_email(email: str) -> str:
    """Normalize email for case-insensitive uniqueness and lookup."""
    return email.strip().lower()


def register_user(db: Session, payload: RegisterRequest) -> User:
    """Register a new customer or supplier user with Argon2 password hashing."""
    email = normalize_email(payload.email)
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        phone=payload.phone.strip() if payload.phone else None,
        role=PlatformRole(payload.role),
        status=UserStatus.ACTIVE,
        is_email_verified=False,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from exc

    db.refresh(user)
    return user


def authenticate_user(db: Session, *, email: str, password: str) -> User:
    """Authenticate credentials and enforce active account status."""
    normalized = normalize_email(email)
    user = db.scalar(select(User).where(User.email == normalized))
    if user is None or not verify_password(password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    if user.status != UserStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Account is {user.status.value}. Please contact support.",
        )

    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    user.last_login_at = datetime.now(UTC)
    db.commit()
    db.refresh(user)
    return user


def issue_session_tokens(
    db: Session,
    *,
    user: User,
    settings: Settings,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> tuple[str, int, str]:
    """Create a short-lived JWT access token and persist a hashed refresh token."""
    access_token, expires_in = create_access_token(
        user_id=user.id,
        role=user.role.value,
        settings=settings,
    )
    raw_refresh = generate_refresh_token()
    refresh_record = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_refresh),
        expires_at=datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        user_agent=user_agent[:512] if user_agent else None,
        ip_address=ip_address[:64] if ip_address else None,
    )
    db.add(refresh_record)
    db.commit()
    return access_token, expires_in, raw_refresh


def rotate_refresh_token(
    db: Session,
    *,
    raw_refresh_token: str | None,
    settings: Settings,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> tuple[User, str, int, str]:
    """Validate and rotate a refresh token, revoking all user sessions on reuse."""
    if not raw_refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing refresh token.",
        )

    token_hash = hash_refresh_token(raw_refresh_token)
    token_record = db.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update()
    )
    if token_record is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token.",
        )

    now = datetime.now(UTC)

    # Reuse of an already-revoked token indicates potential theft: revoke all sessions.
    if token_record.revoked_at is not None:
        revoke_all_user_tokens(db, user_id=token_record.user_id)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token was already used or revoked. Please sign in again.",
        )

    if _ensure_utc(token_record.expires_at) <= now:
        token_record.revoked_at = now
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has expired.",
        )

    user = db.get(User, token_record.user_id)
    if user is None or user.status != UserStatus.ACTIVE:
        token_record.revoked_at = now
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive.",
        )

    new_raw_refresh = generate_refresh_token()
    new_record = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(new_raw_refresh),
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        user_agent=user_agent[:512] if user_agent else None,
        ip_address=ip_address[:64] if ip_address else None,
    )
    db.add(new_record)
    db.flush()

    token_record.revoked_at = now
    token_record.replaced_by_token_id = new_record.id
    db.commit()

    access_token, expires_in = create_access_token(
        user_id=user.id,
        role=user.role.value,
        settings=settings,
    )
    return user, access_token, expires_in, new_raw_refresh


def revoke_refresh_token(db: Session, *, raw_refresh_token: str | None) -> None:
    """Revoke a single refresh token if present."""
    if not raw_refresh_token:
        return

    token_hash = hash_refresh_token(raw_refresh_token)
    token_record = db.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == token_hash)
        .with_for_update()
    )
    if token_record is not None and token_record.revoked_at is None:
        token_record.revoked_at = datetime.now(UTC)
        db.commit()


def revoke_all_user_tokens(db: Session, *, user_id: uuid.UUID) -> None:
    """Revoke all active refresh tokens belonging to a user."""
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    db.commit()


def update_user_status(
    db: Session,
    *,
    user_id: uuid.UUID,
    new_status: UserStatus,
) -> User:
    """Update a user's account status and revoke sessions if deactivated/suspended."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    user.status = new_status
    db.commit()
    db.refresh(user)

    if new_status != UserStatus.ACTIVE:
        revoke_all_user_tokens(db, user_id=user.id)

    return user


def list_users_for_admin(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
) -> AdminUserListResponse:
    """Return a paginated, deterministically ordered list of platform users."""
    total = int(db.scalar(select(func.count(User.id))) or 0)
    total_pages = max(1, math.ceil(total / page_size))

    users = db.scalars(
        select(User)
        .order_by(User.created_at.desc(), User.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return AdminUserListResponse(
        items=[UserPublic.model_validate(user) for user in users],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )
