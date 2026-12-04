"""Email provider abstraction failing closed unless explicit production email credentials exist."""

from dataclasses import dataclass
from datetime import UTC, datetime
import threading
from typing import Protocol, runtime_checkable

from app.core.config import Settings


@dataclass(frozen=True, slots=True)
class EmailMessage:
    recipient_email: str
    subject: str
    body_text: str


@dataclass(frozen=True, slots=True)
class EmailDispatchResult:
    provider: str
    sent: bool
    skipped_disabled: bool
    error_message: str | None = None
    sent_at: datetime | None = None


@runtime_checkable
class EmailProvider(Protocol):
    @property
    def provider_name(self) -> str: ...

    def send_email(self, message: EmailMessage) -> EmailDispatchResult: ...


class DisabledEmailProvider:
    """Fail-closed adapter used when live email sending is disabled."""

    @property
    def provider_name(self) -> str:
        return "disabled"

    def send_email(self, message: EmailMessage) -> EmailDispatchResult:
        _ = message
        return EmailDispatchResult(
            provider=self.provider_name,
            sent=False,
            skipped_disabled=True,
            error_message="Live customer email delivery is disabled.",
        )


class DevMemoryEmailProvider:
    """Thread-safe non-production adapter capturing emails in memory without network delivery."""

    def __init__(self, *, settings: Settings) -> None:
        if settings.APP_ENV.strip().lower() == "production":
            raise RuntimeError(
                "DevMemoryEmailProvider cannot be instantiated in production."
            )
        self._lock = threading.Lock()
        self.sent_messages: list[EmailMessage] = []

    @property
    def provider_name(self) -> str:
        return "dev_memory"

    def send_email(self, message: EmailMessage) -> EmailDispatchResult:
        with self._lock:
            if len(self.sent_messages) >= 500:
                self.sent_messages.pop(0)
            self.sent_messages.append(message)
        return EmailDispatchResult(
            provider=self.provider_name,
            sent=True,
            skipped_disabled=False,
            sent_at=datetime.now(UTC),
        )


_email_lock = threading.Lock()
_email_cache: dict[tuple[str, str], EmailProvider] = {}


def clear_email_provider_cache() -> None:
    with _email_lock:
        _email_cache.clear()


def get_email_provider(settings: Settings) -> EmailProvider:
    app_env = settings.APP_ENV.strip().lower()
    configured = getattr(settings, "EMAIL_PROVIDER", None)
    if app_env == "production":
        effective = "disabled"
    else:
        effective = configured or "dev_memory"
    key = (app_env, effective)
    with _email_lock:
        existing = _email_cache.get(key)
        if existing is not None:
            return existing
        if effective == "disabled" or app_env == "production":
            inst: EmailProvider = DisabledEmailProvider()
        else:
            inst = DevMemoryEmailProvider(settings=settings)
        _email_cache[key] = inst
        return inst
