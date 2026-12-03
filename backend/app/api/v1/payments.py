"""Stage 5.2.2 Step 4: Buyer payment initiation/status/reconciliation and raw-body webhook endpoints."""

import uuid

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.payments import PaymentProvider, get_payment_provider
from app.models.user import User
from app.schemas.payment import (
    BuyerOrderPaymentStatusOut,
    BuyerPaymentAttemptOut,
    PaymentInitiateRequest,
    PaymentReconcileRequest,
    PaymentReconciliationOut,
    PaymentWebhookAckOut,
)
from app.services import payment_service

router = APIRouter(tags=["payments"])

MAX_WEBHOOK_BODY_BYTES = 256 * 1024  # 256 KB hard limit


async def _read_bounded_raw_body(request: Request, *, max_bytes: int) -> bytes:
    """Stream exact request body bytes with a strict size cap before signature checks."""
    raw_content_length = request.headers.get("content-length")
    if raw_content_length is not None:
        try:
            if int(raw_content_length) > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="Webhook payload exceeds maximum allowed size (256 KB).",
                )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Content-Length header.",
            ) from exc

    chunks: list[bytes] = []
    total_size = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total_size += len(chunk)
        if total_size > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Webhook payload exceeds maximum allowed size (256 KB).",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post(
    "/orders/{order_id}/payments/initiate",
    response_model=BuyerPaymentAttemptOut,
    status_code=status.HTTP_201_CREATED,
    summary="Initiate or replay a payment attempt for an unpaid buyer order",
)
def initiate_order_payment_endpoint(
    order_id: uuid.UUID,
    request: Request,
    payload: PaymentInitiateRequest | None = Body(default=None),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    provider: PaymentProvider = Depends(get_payment_provider),
    settings: Settings = Depends(get_settings),
) -> JSONResponse:
    _ = payload  # Strict extra="forbid" body validation only; amount/currency come from DB Order.
    attempt, created = payment_service.initiate_order_payment(
        db,
        order_id=order_id,
        buyer_user=current_user,
        raw_idempotency_key=idempotency_key,
        provider=provider,
        settings=settings,
        ip_address=request.client.host if request.client else None,
    )
    out = payment_service.to_buyer_payment_attempt_out(attempt)
    return JSONResponse(
        status_code=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        content=out.model_dump(mode="json"),
    )


@router.get(
    "/orders/{order_id}/payments",
    response_model=BuyerOrderPaymentStatusOut,
    summary="Inspect sanitized buyer payment status, attempts, and refunds for an order",
)
def get_buyer_order_payments_endpoint(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BuyerOrderPaymentStatusOut:
    return payment_service.get_buyer_order_payment_status(
        db,
        order_id=order_id,
        buyer_user=current_user,
    )


@router.post(
    "/orders/{order_id}/payments/reconcile",
    response_model=PaymentReconciliationOut,
    summary="Reconcile order payment status directly with provider outside DB locks",
)
def reconcile_order_payment_endpoint(
    order_id: uuid.UUID,
    request: Request,
    payload: PaymentReconcileRequest | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    provider: PaymentProvider = Depends(get_payment_provider),
    settings: Settings = Depends(get_settings),
) -> PaymentReconciliationOut:
    attempt_id = payload.attempt_id if payload is not None else None
    order_row, attempt = payment_service.reconcile_order_payment(
        db,
        order_id=order_id,
        actor_user=current_user,
        provider=provider,
        settings=settings,
        attempt_id=attempt_id,
        ip_address=request.client.host if request.client else None,
    )
    return PaymentReconciliationOut(
        order_id=order_row.id,
        order_number=order_row.order_number,
        order_status=order_row.order_status,
        payment_status=order_row.payment_status,
        attempt=payment_service.to_buyer_payment_attempt_out(attempt),
    )


@router.post(
    "/payments/webhooks/{provider_name}",
    response_model=PaymentWebhookAckOut,
    summary="Verify raw-body HMAC webhook and atomically process payment/refund state",
)
async def receive_payment_webhook(
    provider_name: str,
    request: Request,
    db: Session = Depends(get_db),
    provider: PaymentProvider = Depends(get_payment_provider),
    settings: Settings = Depends(get_settings),
) -> PaymentWebhookAckOut:
    # Check active environment and provider identity BEFORE reading large bodies or touching DB.
    if (
        settings.APP_ENV.strip().lower() == "production"
        or provider.provider_name == "disabled"
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Online payments are currently disabled in this environment.",
        )

    normalized_provider = provider_name.strip().lower()
    if normalized_provider != provider.provider_name:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment webhook provider is not configured.",
        )

    raw_body = await _read_bounded_raw_body(
        request, max_bytes=MAX_WEBHOOK_BODY_BYTES
    )
    normalized_headers = {str(k).lower(): str(v) for k, v in request.headers.items()}
    ip_address = request.client.host if request.client else None

    event, outcome = await run_in_threadpool(
        payment_service.process_payment_webhook,
        db,
        raw_body=raw_body,
        headers=normalized_headers,
        provider=provider,
        settings=settings,
        ip_address=ip_address,
    )
    return PaymentWebhookAckOut(
        received=True,
        status=outcome,
        event_id=event.provider_event_id,
    )
