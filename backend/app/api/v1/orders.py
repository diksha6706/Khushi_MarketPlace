"""Stage 5.2.1 Buyer order creation, idempotency, cancellation, and query endpoints."""

import uuid

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.models.order import OrderStatus
from app.models.user import User
from app.schemas.order import (
    OrderCancelRequest,
    OrderCreateRequest,
    OrderListResponse,
    OrderOut,
)
from app.services import order_service

router = APIRouter(prefix="/orders", tags=["orders"])


@router.post(
    "",
    response_model=OrderOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a multi-supplier order with timed stock reservations and idempotency",
)
def create_order(
    payload: OrderCreateRequest,
    request: Request,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> JSONResponse:
    order_out, created = order_service.create_order(
        db,
        buyer_user=current_user,
        payload=payload,
        raw_idempotency_key=idempotency_key,
        settings=settings,
        ip_address=request.client.host if request.client else None,
    )
    return JSONResponse(
        status_code=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        content=order_out.model_dump(mode="json"),
    )


@router.get(
    "",
    response_model=OrderListResponse,
    summary="List buyer orders (personal and active approved B2B organizations)",
)
def list_my_orders(
    order_status: OrderStatus | None = Query(default=None, alias="status"),
    buyer_business_id: uuid.UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderListResponse:
    return order_service.list_buyer_orders(
        db,
        buyer_user=current_user,
        order_status=order_status,
        buyer_business_id=buyer_business_id,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{order_id}",
    response_model=OrderOut,
    summary="Inspect a buyer order, supplier sub-orders, items, and reservations",
)
def get_my_order(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    return order_service.get_buyer_order_detail(
        db, order_id=order_id, buyer_user=current_user
    )


@router.post(
    "/{order_id}/cancel",
    response_model=OrderOut,
    summary="Cancel an unpaid pending_payment order and release stock reservations",
)
def cancel_my_unpaid_order(
    order_id: uuid.UUID,
    payload: OrderCancelRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    return order_service.cancel_unpaid_order(
        db,
        order_id=order_id,
        buyer_user=current_user,
        reason=payload.reason,
        ip_address=request.client.host if request.client else None,
    )
