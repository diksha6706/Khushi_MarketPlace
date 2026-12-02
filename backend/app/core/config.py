"""Application configuration loaded from environment variables."""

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
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    def validate_production_ready(self) -> None:
        """Fail fast at startup when APP_ENV=production has unsafe or incomplete config."""
        if self.APP_ENV.strip().lower() != "production":
            return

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
