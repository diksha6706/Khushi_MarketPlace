"""FastAPI dependency and thread-safe per-worker cache for PaymentProvider."""

import threading

from fastapi import Depends

from app.core.config import Settings, get_settings
from app.core.payments.base import PaymentProvider
from app.core.payments.sandbox import (
    DisabledPaymentProvider,
    SandboxPaymentProvider,
)

_provider_cache_lock = threading.Lock()
_payment_provider_cache: dict[tuple[str, str, str, int], PaymentProvider] = {}


def clear_payment_provider_cache() -> None:
    """Clear cached per-worker PaymentProvider instances (for tests)."""
    with _provider_cache_lock:
        _payment_provider_cache.clear()


def get_payment_provider(
    settings: Settings = Depends(get_settings),
) -> PaymentProvider:
    """Return cached per-worker PaymentProvider respecting production fail-closed rules."""
    app_env = settings.APP_ENV.strip().lower()
    effective_provider = (
        "disabled" if app_env == "production" else settings.payment_provider_effective
    )
    cache_key = (
        app_env,
        effective_provider,
        settings.payment_webhook_secret_effective,
        settings.PAYMENT_WEBHOOK_TOLERANCE_SECONDS,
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
        else:
            provider = SandboxPaymentProvider(settings=settings)

        if len(_payment_provider_cache) >= 8:
            _payment_provider_cache.clear()
        _payment_provider_cache[cache_key] = provider
        return provider
