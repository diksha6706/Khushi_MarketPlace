"""Private S3-compatible object storage service (MinIO locally, AWS S3 in production)."""

import hashlib
import os
import re
import uuid

import boto3
from botocore.client import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, HTTPException, status

from app.core.config import Settings, get_settings

ALLOWED_MAGIC_SIGNATURES: list[tuple[bytes, str, str]] = [
    (b"%PDF-", "application/pdf", "pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png", "png"),
    (b"\xff\xd8\xff", "image/jpeg", "jpg"),
]

ALLOWED_EXTENSIONS = {
    "application/pdf": {".pdf"},
    "image/png": {".png"},
    "image/jpeg": {".jpg", ".jpeg"},
    "image/webp": {".webp"},
    "video/mp4": {".mp4", ".m4v"},
    "video/webm": {".webm"},
}


def sanitize_filename(filename: str) -> str:
    """Strip paths and unsafe characters while keeping a readable filename."""
    base = os.path.basename(filename or "document")
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("._")
    return (cleaned or "document")[:200]


def _detect_media_mime(content: bytes, allowed_kind: str) -> tuple[str, str] | None:
    """Detect supported mime type and extension from file magic bytes."""
    if allowed_kind == "document":
        for magic, mime, ext in ALLOWED_MAGIC_SIGNATURES:
            if content.startswith(magic):
                return mime, ext
        return None

    if allowed_kind == "image":
        if content.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png", "png"
        if content.startswith(b"\xff\xd8\xff"):
            return "image/jpeg", "jpg"
        if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
            return "image/webp", "webp"
        return None

    if allowed_kind == "video":
        if len(content) >= 12 and content[4:8] == b"ftyp":
            return "video/mp4", "mp4"
        if content.startswith(b"\x1a\x45\xdf\xa3"):
            return "video/webm", "webm"
        return None

    return None


def _validate_bytes_common(
    *,
    content: bytes,
    filename: str,
    declared_content_type: str | None,
    max_size_bytes: int,
    allowed_kind: str,
    unsupported_message: str,
) -> tuple[str, str, str, str]:
    """Shared validation for size, magic bytes, extension, MIME, and SHA-256."""
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    if len(content) > max_size_bytes:
        max_mb = max(1, max_size_bytes // (1024 * 1024))
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds maximum allowed size of {max_mb} MB.",
        )

    detected = _detect_media_mime(content, allowed_kind)
    if detected is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=unsupported_message,
        )
    detected_mime, canonical_ext = detected

    safe_name = sanitize_filename(filename)
    _, file_ext = os.path.splitext(safe_name.lower())
    if file_ext and file_ext not in ALLOWED_EXTENSIONS[detected_mime]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File extension does not match actual file contents.",
        )

    if declared_content_type and declared_content_type not in (
        detected_mime,
        "application/octet-stream",
    ):
        if not (detected_mime == "image/jpeg" and declared_content_type == "image/jpg"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Declared content type does not match actual file contents.",
            )

    checksum = hashlib.sha256(content).hexdigest()
    return detected_mime, canonical_ext, safe_name, checksum


def validate_document_bytes(
    *,
    content: bytes,
    filename: str,
    declared_content_type: str | None,
    max_size_bytes: int,
) -> tuple[str, str, str, str]:
    """Validate PDF, PNG, or JPEG documents."""
    return _validate_bytes_common(
        content=content,
        filename=filename,
        declared_content_type=declared_content_type,
        max_size_bytes=max_size_bytes,
        allowed_kind="document",
        unsupported_message="Unsupported file type. Only PDF, PNG, and JPEG documents are accepted.",
    )


def validate_diamond_media_bytes(
    *,
    media_type: str,
    content: bytes,
    filename: str,
    declared_content_type: str | None,
    max_size_bytes: int,
) -> tuple[str, str, str, str]:
    """Validate diamond images (PNG/JPEG/WEBP) or videos (MP4/WebM)."""
    unsupported = (
        "Unsupported image type. Only PNG, JPEG, and WEBP images are accepted."
        if media_type == "image"
        else "Unsupported video type. Only MP4 and WebM videos are accepted."
    )
    return _validate_bytes_common(
        content=content,
        filename=filename,
        declared_content_type=declared_content_type,
        max_size_bytes=max_size_bytes,
        allowed_kind=media_type,
        unsupported_message=unsupported,
    )


class S3StorageService:
    """Wrapper around boto3 S3 client supporting MinIO (local) and AWS S3 (prod)."""

    def __init__(self, settings: Settings, client=None) -> None:
        self.settings = settings
        self.bucket_name = settings.S3_BUCKET_NAME
        self.provider_name = "minio" if settings.S3_ENDPOINT_URL else "s3"

        if client is not None:
            self._client = client
            return

        if not settings.S3_ACCESS_KEY or not settings.S3_SECRET_KEY:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Document storage credentials are not configured.",
            )

        self._client = boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT_URL or None,
            aws_access_key_id=settings.S3_ACCESS_KEY,
            aws_secret_access_key=settings.S3_SECRET_KEY,
            region_name=settings.S3_REGION,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
            ),
        )

    def ensure_private_bucket(self) -> None:
        """Create the private bucket if missing and block public access on AWS S3."""
        try:
            self._client.head_bucket(Bucket=self.bucket_name)
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code not in {"404", "NoSuchBucket", "NotFound"}:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Unable to verify document storage bucket.",
                ) from exc

            create_kwargs = {"Bucket": self.bucket_name}
            if (
                not self.settings.S3_ENDPOINT_URL
                and self.settings.S3_REGION != "us-east-1"
            ):
                create_kwargs["CreateBucketConfiguration"] = {
                    "LocationConstraint": self.settings.S3_REGION
                }
            self._client.create_bucket(**create_kwargs)

            if not self.settings.S3_ENDPOINT_URL:
                self._client.put_public_access_block(
                    Bucket=self.bucket_name,
                    PublicAccessBlockConfiguration={
                        "BlockPublicAcls": True,
                        "IgnorePublicAcls": True,
                        "BlockPublicPolicy": True,
                        "RestrictPublicBuckets": True,
                    },
                )

    def build_storage_key(
        self,
        *,
        business_id: uuid.UUID,
        document_type: str,
        extension: str,
    ) -> str:
        """Build an opaque randomized object key for business documents."""
        return f"businesses/{business_id}/{document_type}/{uuid.uuid4().hex}.{extension}"

    def build_supplier_kyc_key(
        self,
        *,
        supplier_profile_id: uuid.UUID,
        document_type: str,
        extension: str,
    ) -> str:
        """Build an opaque randomized object key for supplier KYC documents."""
        return f"suppliers/{supplier_profile_id}/kyc/{document_type}/{uuid.uuid4().hex}.{extension}"

    def build_diamond_media_key(
        self,
        *,
        diamond_id: uuid.UUID,
        media_type: str,
        extension: str,
    ) -> str:
        """Build an opaque randomized object key for diamond images/videos."""
        return f"diamonds/{diamond_id}/media/{media_type}/{uuid.uuid4().hex}.{extension}"

    def build_diamond_cert_key(
        self,
        *,
        diamond_id: uuid.UUID,
        cert_id: uuid.UUID,
        extension: str,
    ) -> str:
        """Build an opaque randomized object key for diamond certificate files."""
        return f"diamonds/{diamond_id}/certs/{cert_id}/{uuid.uuid4().hex}.{extension}"

    def put_private_object(
        self,
        *,
        storage_key: str,
        content: bytes,
        content_type: str,
    ) -> None:
        """Upload bytes to the private bucket without public ACLs."""
        try:
            self.ensure_private_bucket()
            put_kwargs = {
                "Bucket": self.bucket_name,
                "Key": storage_key,
                "Body": content,
                "ContentType": content_type,
            }
            if not self.settings.S3_ENDPOINT_URL:
                put_kwargs["ServerSideEncryption"] = "AES256"
            self._client.put_object(**put_kwargs)
        except HTTPException:
            raise
        except (BotoCoreError, ClientError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Failed to store document in private object storage.",
            ) from exc

    def generate_presigned_download_url(
        self,
        *,
        storage_key: str,
        filename: str,
        content_type: str,
        expires_in: int | None = None,
    ) -> str:
        """Generate a short-lived presigned GET URL for controlled access."""
        ttl = expires_in or self.settings.PRESIGNED_URL_EXPIRE_SECONDS
        safe_name = sanitize_filename(filename)
        try:
            return self._client.generate_presigned_url(
                "get_object",
                Params={
                    "Bucket": self.bucket_name,
                    "Key": storage_key,
                    "ResponseContentDisposition": f'inline; filename="{safe_name}"',
                    "ResponseContentType": content_type,
                },
                ExpiresIn=ttl,
            )
        except (BotoCoreError, ClientError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Failed to generate document download URL.",
            ) from exc

    def generate_presigned_upload_url(
        self,
        *,
        storage_key: str,
        content_type: str,
        expires_in: int | None = None,
    ) -> str:
        """Generate a short-lived presigned PUT URL for private uploads."""
        ttl = expires_in or self.settings.PRESIGNED_URL_EXPIRE_SECONDS
        try:
            return self._client.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": self.bucket_name,
                    "Key": storage_key,
                    "ContentType": content_type,
                },
                ExpiresIn=ttl,
            )
        except (BotoCoreError, ClientError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Failed to generate document upload URL.",
            ) from exc

    def delete_object(self, *, storage_key: str) -> None:
        """Delete an object from the private bucket."""
        try:
            self._client.delete_object(Bucket=self.bucket_name, Key=storage_key)
        except (BotoCoreError, ClientError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Failed to delete document from private object storage.",
            ) from exc


def get_storage_service(
    settings: Settings = Depends(get_settings),
) -> S3StorageService:
    """FastAPI dependency returning configured S3/MinIO storage service."""
    return S3StorageService(settings=settings)
