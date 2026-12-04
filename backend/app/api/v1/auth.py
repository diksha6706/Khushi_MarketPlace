"""Authentication endpoints: register, login, refresh rotation, logout, and me."""

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.rate_limit import enforce_auth_rate_limit
from app.models.user import User
from app.schemas.auth import (
    AuthTokenResponse,
    ChangePasswordRequest,
    LoginRequest,
    RegisterRequest,
    UserPublic,
    UserSessionOut,
)
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_refresh_cookie(
    response: Response,
    *,
    raw_token: str,
    settings: Settings,
) -> None:
    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        secure=settings.cookie_secure_effective,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        path=f"{settings.API_V1_PREFIX}/auth",
    )


def _clear_refresh_cookie(response: Response, *, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        httponly=True,
        secure=settings.cookie_secure_effective,
        samesite=settings.COOKIE_SAMESITE,
        path=f"{settings.API_V1_PREFIX}/auth",
    )


@router.post(
    "/register",
    response_model=UserPublic,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new customer or supplier user account",
)
def register(
    payload: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    """Create a new active user with Argon2-hashed credentials."""
    enforce_auth_rate_limit(request, scope="auth_register", settings=settings, max_per_minute=20)
    return auth_service.register_user(db, payload)


@router.post(
    "/login",
    response_model=AuthTokenResponse,
    summary="Sign in and receive short-lived JWT + HttpOnly refresh cookie",
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthTokenResponse:
    """Authenticate user credentials and start a rotating refresh session."""
    enforce_auth_rate_limit(request, scope="auth_login", settings=settings, max_per_minute=30)
    user = auth_service.authenticate_user(
        db,
        email=payload.email,
        password=payload.password,
    )
    access_token, expires_in, raw_refresh = auth_service.issue_session_tokens(
        db,
        user=user,
        settings=settings,
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    _set_refresh_cookie(response, raw_token=raw_refresh, settings=settings)

    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserPublic.model_validate(user),
    )


@router.post(
    "/refresh",
    response_model=AuthTokenResponse,
    summary="Rotate HttpOnly refresh token and issue a fresh JWT access token",
)
def refresh(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthTokenResponse:
    """Rotate the refresh token cookie and return a fresh access token."""
    enforce_auth_rate_limit(request, scope="auth_refresh", settings=settings, max_per_minute=60)
    raw_refresh = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    user, access_token, expires_in, new_raw_refresh = auth_service.rotate_refresh_token(
        db,
        raw_refresh_token=raw_refresh,
        settings=settings,
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    _set_refresh_cookie(response, raw_token=new_raw_refresh, settings=settings)

    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserPublic.model_validate(user),
    )


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke current refresh token and clear session cookie",
)
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Revoke refresh token in PostgreSQL and clear the HttpOnly cookie."""
    raw_refresh = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    auth_service.revoke_refresh_token(db, raw_refresh_token=raw_refresh)
    _clear_refresh_cookie(response, settings=settings)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke all refresh sessions for the authenticated user",
)
def logout_all(
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Revoke all active refresh tokens belonging to the current user."""
    auth_service.revoke_all_user_tokens(db, user_id=current_user.id)
    _clear_refresh_cookie(response, settings=settings)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get(
    "/me",
    response_model=UserPublic,
    summary="Return the currently authenticated user profile",
)
def read_me(current_user: User = Depends(get_current_user)) -> UserPublic:
    """Return authenticated user profile without sensitive fields."""
    return UserPublic.model_validate(current_user)


@router.get(
    "/sessions",
    response_model=list[UserSessionOut],
    summary="List active refresh sessions for the authenticated user",
)
def list_my_sessions(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[UserSessionOut]:
    raw_refresh = request.cookies.get(settings.REFRESH_COOKIE_NAME)
    rows = auth_service.list_active_sessions(
        db, user_id=current_user.id, raw_current_refresh_token=raw_refresh
    )
    return [UserSessionOut(**r) for r in rows]


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke a single active refresh session by ID",
)
def revoke_my_session(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    auth_service.revoke_session_by_id(
        db, user_id=current_user.id, session_id=session_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/change-password",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Change password cleanly and revoke existing refresh sessions",
)
def change_password(
    payload: ChangePasswordRequest,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    auth_service.change_user_password(
        db,
        user=current_user,
        current_password=payload.current_password,
        new_password=payload.new_password,
    )
    _clear_refresh_cookie(response, settings=settings)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
