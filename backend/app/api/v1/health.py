"""Health check endpoint verifying live PostgreSQL connectivity."""

import logging
from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import check_database_connectivity, get_db

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Schema for /api/v1/health response."""

    status: str
    service: str
    environment: str
    database: str
    default_currency: str


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Verify API and live PostgreSQL connectivity",
)
def health_check(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> HealthResponse | JSONResponse:
    """Run SELECT 1 against PostgreSQL and report real connectivity status."""
    try:
        is_connected = check_database_connectivity(db)
        if not is_connected:
            raise SQLAlchemyError("Unexpected result from SELECT 1")
    except SQLAlchemyError as exc:
        logger.error("Database health check failed: %s", exc.__class__.__name__)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "unhealthy",
                "service": settings.APP_NAME,
                "environment": settings.APP_ENV,
                "database": "disconnected",
                "default_currency": settings.DEFAULT_CURRENCY,
            },
        )

    return HealthResponse(
        status="healthy",
        service=settings.APP_NAME,
        environment=settings.APP_ENV,
        database="connected",
        default_currency=settings.DEFAULT_CURRENCY,
    )
