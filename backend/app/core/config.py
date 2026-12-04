"""Application configuration loaded from environment variables."""

from decimal import Decimal
from functools import lru_cache
from typing import Literal
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the KHUSHI FastAPI backend."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    APP_NAME: str = "KHUSHI Marketplace API"
    APP_ENV: str = "development"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"
    DEFAULT_CURRENCY: str = "INR"
    DEFAULT_COMMISSION_RATE: Decimal = Decimal("0.0250")
    ORDER_RESERVATION_TTL_MINUTES: int = 15
    PAYMENT_PROVIDER: Literal["disabled", "sandbox", "razorpay"] | None = None
    PAYMENT_LIVE_MODE_ENABLED: bool = False
    PAYMENT_WEBHOOK_SECRET: str | None = None
    PAYMENT_WEBHOOK_TOLERANCE_SECONDS: int = 300
    RAZORPAY_KEY_ID: str | None = None
    RAZORPAY_KEY_SECRET: str | None = None
    RAZORPAY_WEBHOOK_SECRET: str | None = None
    EMAIL_PROVIDER: Literal["disabled", "dev_memory"] | None = None
    RATE_LIMIT_ENABLED: bool = True
    TEST_AUTH_RATE_LIMIT_PER_MINUTE: int = 300
    TRUSTED_PROXY_HOSTS: str = "127.0.0.1"

    DATABASE_URL: str
    CORS_ORIGINS: str = "http://localhost:3000"

    # Authentication & Token configuration (never hardcode real secrets)
    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 14
    REFRESH_COOKIE_NAME: str = "khushi_refresh_token"
    COOKIE_SAMESITE: Literal["lax", "strict", "none"] = "lax"
    COOKIE_SECURE: bool | None = None

    # Private S3-compatible document storage (MinIO locally, AWS S3 in production)
    S3_ENDPOINT_URL: str | None = None
    S3_BUCKET_NAME: str = "khushi-private-docs"
    S3_ACCESS_KEY: str | None = None
    S3_SECRET_KEY: str | None = None
    S3_REGION: str = "ap-south-1"
    MAX_DOCUMENT_SIZE_BYTES: int = 10 * 1024 * 1024
    MAX_MEDIA_IMAGE_SIZE_BYTES: int = 10 * 1024 * 1024
    MAX_MEDIA_VIDEO_SIZE_BYTES: int = 50 * 1024 * 1024
    PRESIGNED_URL_EXPIRE_SECONDS: int = 300

    @field_validator("DEFAULT_CURRENCY")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        normalized = value.strip().upper()
        if len(normalized) != 3 or not normalized.isalpha():
            raise ValueError("DEFAULT_CURRENCY must be a 3-letter ISO 4217 code.")
        return normalized

    @field_validator("DEFAULT_COMMISSION_RATE")
    @classmethod
    def validate_commission_rate(cls, value: Decimal) -> Decimal:
        if value < Decimal("0") or value >= Decimal("1"):
            raise ValueError(
                "DEFAULT_COMMISSION_RATE must be between 0.0000 and 0.9999."
            )
        return value.quantize(Decimal("0.0001"))

    @field_validator("ORDER_RESERVATION_TTL_MINUTES")
    @classmethod
    def validate_reservation_ttl(cls, value: int) -> int:
        if value < 1 or value > 1440:
            raise ValueError(
                "ORDER_RESERVATION_TTL_MINUTES must be between 1 and 1440."
            )
        return value

    @field_validator("PAYMENT_WEBHOOK_TOLERANCE_SECONDS")
    @classmethod
    def validate_webhook_tolerance(cls, value: int) -> int:
        if value < 30 or value > 3600:
            raise ValueError(
                "PAYMENT_WEBHOOK_TOLERANCE_SECONDS must be between 30 and 3600."
            )
        return value

    @field_validator("PAYMENT_PROVIDER", mode="before")
    @classmethod
    def normalize_payment_provider(cls, value):
        if value is None or value == "":
            return None
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("JWT_SECRET_KEY")
    @classmethod
    def validate_jwt_secret(cls, value: str) -> str:
        if len(value.strip()) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters long.")
        return value

    @field_validator("COOKIE_SECURE", mode="before")
    @classmethod
    def parse_optional_bool(cls, value):
        if value == "" or value is None:
            return None
        return value

    @property
    def cookie_secure_effective(self) -> bool:
        if self.COOKIE_SECURE is not None:
            return self.COOKIE_SECURE
        return self.APP_ENV.lower() == "production"

    @property
    def payment_provider_effective(self) -> Literal["disabled", "sandbox", "razorpay"]:
        if self.PAYMENT_PROVIDER is not None:
            return self.PAYMENT_PROVIDER
        if self.APP_ENV.strip().lower() == "production":
            return "disabled"
        return "sandbox"

    @property
    def payment_webhook_secret_effective(self) -> str:
        if self.PAYMENT_WEBHOOK_SECRET and self.PAYMENT_WEBHOOK_SECRET.strip():
            return self.PAYMENT_WEBHOOK_SECRET.strip()
        if self.APP_ENV.strip().lower() == "production":
            return ""
        return "khushi_dev_only_sandbox_webhook_secret_32chars"

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    def validate_production_ready(self) -> None:
        """Fail fast at startup when APP_ENV=production has unsafe or incomplete config."""
        if self.APP_ENV.strip().lower() != "production":
            return

        if self.payment_provider_effective == "sandbox":
            raise ValueError(
                "Sandbox payment provider cannot be enabled when APP_ENV=production."
            )
        if self.payment_provider_effective == "razorpay":
            if (
                not self.PAYMENT_LIVE_MODE_ENABLED
                or not (self.RAZORPAY_KEY_ID or "").strip()
                or not (self.RAZORPAY_KEY_SECRET or "").strip()
                or not (self.RAZORPAY_WEBHOOK_SECRET or "").strip()
            ):
                raise ValueError(
                    "Razorpay in production requires PAYMENT_LIVE_MODE_ENABLED=true and non-empty Razorpay credentials."
                )

        placeholder_markers = (
            "replace_with",
            "change_me",
            "example",
            "dummy",
            "insecure",
        )
        jwt_lower = self.JWT_SECRET_KEY.strip().lower()
        if any(marker in jwt_lower for marker in placeholder_markers) or len(
            set(self.JWT_SECRET_KEY.strip())
        ) < 8:
            raise ValueError(
                "Production JWT_SECRET_KEY must be a strong non-placeholder secret."
            )

        origins = self.cors_origins_list
        if not origins:
            raise ValueError("Production CORS_ORIGINS must specify at least one origin.")
        for origin in origins:
            if "*" in origin or not (
                origin.startswith("https://") or origin.startswith("http://")
            ):
                raise ValueError(
                    f"Invalid production CORS origin '{origin}'. Wildcards are forbidden."
                )

        if not self.S3_BUCKET_NAME or any(
            marker in self.S3_BUCKET_NAME.lower() for marker in placeholder_markers
        ):
            raise ValueError("Production S3_BUCKET_NAME must be configured.")

        if self.S3_ENDPOINT_URL:
            if not self.S3_ACCESS_KEY or not self.S3_SECRET_KEY:
                raise ValueError(
                    "S3_ACCESS_KEY and S3_SECRET_KEY are required when S3_ENDPOINT_URL is set in production."
                )
        elif bool(self.S3_ACCESS_KEY) != bool(self.S3_SECRET_KEY):
            raise ValueError(
                "Both S3_ACCESS_KEY and S3_SECRET_KEY must be provided together (or omitted for IAM role)."
            )

        for key_name, key_val in (
            ("S3_ACCESS_KEY", self.S3_ACCESS_KEY),
            ("S3_SECRET_KEY", self.S3_SECRET_KEY),
        ):
            if key_val and any(
                marker in key_val.lower() for marker in placeholder_markers
            ):
                raise ValueError(
                    f"Production {key_name} cannot use a placeholder value."
                )


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
