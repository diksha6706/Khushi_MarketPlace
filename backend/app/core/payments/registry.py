"""FastAPI dependency and thread-safe per-worker cache for PaymentProvider."""

import threading

from fastapi import Depends

from app.core.config import Settings, get_settings
from app.core.payments.base import PaymentProvider
from app.core.payments.razorpay import RazorpayPaymentProvider
from app.core.payments.sandbox import (
    DisabledPaymentProvider,
    SandboxPaymentProvider,
)

_provider_cache_lock = threading.Lock()
_payment_provider_cache: dict[tuple[str, str, str, int, bool], PaymentProvider] = {}


def clear_payment_provider_cache() -> None:
    """Clear cached per-worker PaymentProvider instances (for tests)."""
    with _provider_cache_lock:
        _payment_provider_cache.clear()


def get_payment_provider(
    settings: Settings = Depends(get_settings),
) -> PaymentProvider:
    """Return cached per-worker PaymentProvider respecting production fail-closed rules."""
    app_env = settings.APP_ENV.strip().lower()
    requested = settings.payment_provider_effective
    if app_env == "production":
        if (
            requested == "razorpay"
            and settings.PAYMENT_LIVE_MODE_ENABLED
            and (settings.RAZORPAY_KEY_ID or "").strip()
            and (settings.RAZORPAY_KEY_SECRET or "").strip()
            and (settings.RAZORPAY_WEBHOOK_SECRET or "").strip()
        ):
            effective_provider = "razorpay"
        else:
            effective_provider = "disabled"
    else:
        effective_provider = requested

    cache_key = (
        app_env,
        effective_provider,
        settings.payment_webhook_secret_effective,
        settings.PAYMENT_WEBHOOK_TOLERANCE_SECONDS,
        settings.PAYMENT_LIVE_MODE_ENABLED,
    )
    cached = _payment_provider_cache.get(cache_key)
    if cached is not None:
        return cached

    with _provider_cache_lock:
        cached = _payment_provider_cache.get(cache_key)
        if cached is not None:
            return cached

        if effective_provider == "disabled":
            provider: PaymentProvider = DisabledPaymentProvider()
        elif effective_provider == "razorpay":
            provider = RazorpayPaymentProvider(settings=settings)
        else:
            provider = SandboxPaymentProvider(settings=settings)

        if len(_payment_provider_cache) >= 8:
            _payment_provider_cache.clear()
        _payment_provider_cache[cache_key] = provider
        return provider
