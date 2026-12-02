"""Document upload, metadata, and presigned download schemas."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.document import DocumentReviewStatus, DocumentType


class DocumentOut(BaseModel):
    """Public metadata for an uploaded business document (never exposes raw bucket keys)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_account_id: uuid.UUID
    uploaded_by_user_id: uuid.UUID | None
    document_type: DocumentType
    original_filename: str
    mime_type: str
    file_size_bytes: int
    sha256_checksum: str
    review_status: DocumentReviewStatus
    review_notes: str | None
    reviewed_at: datetime | None
    created_at: datetime


class DocumentDownloadUrlResponse(BaseModel):
    """Short-lived presigned download URL response."""

    document_id: uuid.UUID
    download_url: str
    expires_in: int
    filename: str
    mime_type: str
