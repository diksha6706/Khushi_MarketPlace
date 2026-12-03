"""Tests for S3/MinIO private storage, document validation, business onboarding, and admin verification."""

import boto3
from botocore.client import Config
from botocore.stub import Stubber

from app.core.config import get_settings
from app.core.security import hash_password
from app.core.storage import S3StorageService, get_storage_service
from app.main import app
from app.models.user import PlatformRole, User, UserStatus


class InMemoryS3Double(S3StorageService):
    """Test double verifying S3StorageService contract without needing a live MinIO daemon."""

    def __init__(self, settings):
        super().__init__(settings=settings, client=object())
        self.objects: dict[str, tuple[bytes, str]] = {}

    def ensure_private_bucket(self) -> None:
        return None

    def put_private_object(self, *, storage_key: str, content: bytes, content_type: str) -> None:
        self.objects[storage_key] = (content, content_type)

    def generate_presigned_download_url(
        self,
        *,
        storage_key: str,
        filename: str,
        content_type: str,
        expires_in: int | None = None,
    ) -> str:
        ttl = expires_in or self.settings.PRESIGNED_URL_EXPIRE_SECONDS
        return (
            f"http://localhost:9000/{self.bucket_name}/{storage_key}"
            f"?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Expires={ttl}"
        )

    def delete_object(self, *, storage_key: str) -> None:
        self.objects.pop(storage_key, None)


def _register_and_login(client, email: str, role: str = "customer", full_name: str = "Owner User"):
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "OnboardPass1",
            "full_name": full_name,
            "role": role,
        },
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "OnboardPass1"},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def _create_admin_and_login(client, db_session, email: str = "verifier@khushi.in") -> str:
    admin = User(
        email=email,
        password_hash=hash_password("AdminVerify1"),
        full_name="KHUSHI Verifier",
        role=PlatformRole.ADMIN,
        status=UserStatus.ACTIVE,
        is_email_verified=True,
    )
    db_session.add(admin)
    db_session.commit()

    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "AdminVerify1"},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


def test_boto3_s3_storage_service_private_bucket_and_presigned_url():
    """Verify real boto3 S3StorageService creates private objects and signed URLs."""
    settings = get_settings()
    s3_client = boto3.client(
        "s3",
        endpoint_url="http://localhost:9000",
        aws_access_key_id="minioadmin",
        aws_secret_access_key="minioadmin",
        region_name="ap-south-1",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    stubber = Stubber(s3_client)
    stubber.add_response("head_bucket", {}, {"Bucket": settings.S3_BUCKET_NAME})
    stubber.add_response(
        "put_object",
        {"ETag": '"abc123"'},
        {
            "Bucket": settings.S3_BUCKET_NAME,
            "Key": "businesses/test/business_registration/sample.pdf",
            "Body": b"%PDF-1.4\n%",
            "ContentType": "application/pdf",
        },
    )

    storage = S3StorageService(settings=settings, client=s3_client)
    with stubber:
        storage.put_private_object(
            storage_key="businesses/test/business_registration/sample.pdf",
            content=b"%PDF-1.4\n%",
            content_type="application/pdf",
        )
        signed_url = storage.generate_presigned_download_url(
            storage_key="businesses/test/business_registration/sample.pdf",
            filename="registration.pdf",
            content_type="application/pdf",
            expires_in=300,
        )

    assert "X-Amz-Signature=" in signed_url
    assert "X-Amz-Expires=300" in signed_url
    assert settings.S3_BUCKET_NAME in signed_url


def test_document_validation_and_access_control(client):
    settings = get_settings()
    storage_double = InMemoryS3Double(settings=settings)
    app.dependency_overrides[get_storage_service] = lambda: storage_double

    try:
        owner_token = _register_and_login(client, "owner.docs@khushi.in")
        outsider_token = _register_and_login(client, "outsider.docs@khushi.in")

        biz = client.post(
            "/api/v1/businesses",
            json={"account_type": "b2b_buyer", "legal_name": "Kaveri Jewels LLP"},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert biz.status_code == 201
        biz_id = biz.json()["id"]

        # Reject spoofed PDF (wrong magic bytes)
        spoofed = client.post(
            f"/api/v1/businesses/{biz_id}/documents",
            data={"document_type": "business_registration"},
            files={"file": ("cert.pdf", b"#!/bin/sh\necho pwned", "application/pdf")},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert spoofed.status_code == 400

        # Reject empty file
        empty = client.post(
            f"/api/v1/businesses/{biz_id}/documents",
            data={"document_type": "business_registration"},
            files={"file": ("empty.pdf", b"", "application/pdf")},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert empty.status_code == 400

        # Reject oversized file
        too_big = client.post(
            f"/api/v1/businesses/{biz_id}/documents",
            data={"document_type": "business_registration"},
            files={
                "file": (
                    "huge.pdf",
                    b"%PDF-1.4\n" + (b"0" * (settings.MAX_DOCUMENT_SIZE_BYTES + 10)),
                    "application/pdf",
                )
            },
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert too_big.status_code == 413

        # Valid PDF succeeds and stores object privately
        valid = client.post(
            f"/api/v1/businesses/{biz_id}/documents",
            data={"document_type": "business_registration"},
            files={"file": ("../../etc/passwd/reg.pdf", b"%PDF-1.4\n%valid", "application/pdf")},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert valid.status_code == 201
        doc_payload = valid.json()
        assert doc_payload["original_filename"] == "reg.pdf"
        assert doc_payload["mime_type"] == "application/pdf"
        assert "storage_key" not in doc_payload
        assert len(storage_double.objects) == 1

        doc_id = doc_payload["id"]

        # Outsider cannot retrieve presigned download URL
        outsider_dl = client.get(
            f"/api/v1/documents/{doc_id}/download-url",
            headers={"Authorization": f"Bearer {outsider_token}"},
        )
        assert outsider_dl.status_code == 403

        # Owner can retrieve presigned download URL
        owner_dl = client.get(
            f"/api/v1/documents/{doc_id}/download-url",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert owner_dl.status_code == 200
        assert "X-Amz-Algorithm" in owner_dl.json()["download_url"]
    finally:
        app.dependency_overrides.pop(get_storage_service, None)


def test_end_to_end_business_onboarding_and_admin_verification(client, db_session):
    settings = get_settings()
    storage_double = InMemoryS3Double(settings=settings)
    app.dependency_overrides[get_storage_service] = lambda: storage_double

    try:
        owner_token = _register_and_login(client, "atelier@khushi.in", role="customer", full_name="Rhea Kapoor")
        manager_token = _register_and_login(client, "ops@khushi.in", role="customer", full_name="Dev Shah")
        admin_token = _create_admin_and_login(client, db_session)

        # 1. Create business in draft status
        biz_res = client.post(
            "/api/v1/businesses",
            json={
                "account_type": "b2b_buyer",
                "legal_name": "Kapoor Heritage Jewellers Pvt Ltd",
                "country": "IN",
                "default_currency": "INR",
            },
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert biz_res.status_code == 201
        biz_id = biz_res.json()["id"]
        assert biz_res.json()["onboarding_status"] == "draft"

        # Add manager to test role enforcement
        add_mgr = client.post(
            f"/api/v1/businesses/{biz_id}/members",
            json={"email": "ops@khushi.in", "member_role": "manager"},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert add_mgr.status_code == 201

        # 2. Submitting incomplete draft fails
        incomplete_submit = client.post(
            f"/api/v1/businesses/{biz_id}/onboarding/submit",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert incomplete_submit.status_code == 400

        # 3. Manager updates business profile details
        upd = client.patch(
            f"/api/v1/businesses/{biz_id}/onboarding",
            json={
                "trade_name": "Kapoor Heritage",
                "registration_number": "U36911MH2020PTC123456",
                "tax_id": "27AABCK1234D1Z5",
                "contact_email": "compliance@kapoorheritage.in",
                "contact_phone": "+91 22 4000 1111",
                "address_line1": "Suite 402, Opera House",
                "city": "Mumbai",
                "state": "Maharashtra",
                "postal_code": "400004",
            },
            headers={"Authorization": f"Bearer {manager_token}"},
        )
        assert upd.status_code == 200
        assert upd.json()["tax_id"] == "27AABCK1234D1Z5"

        # Submitting without any uploaded documents still fails
        no_docs_submit = client.post(
            f"/api/v1/businesses/{biz_id}/onboarding/submit",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert no_docs_submit.status_code == 400

        # 4. Upload required document (PNG magic bytes)
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        doc_res = client.post(
            f"/api/v1/businesses/{biz_id}/documents",
            data={"document_type": "tax_certificate"},
            files={"file": ("gst_cert.png", png_bytes, "image/png")},
            headers={"Authorization": f"Bearer {manager_token}"},
        )
        assert doc_res.status_code == 201
        doc_id = doc_res.json()["id"]

        # Manager cannot submit onboarding (Owner only)
        mgr_submit = client.post(
            f"/api/v1/businesses/{biz_id}/onboarding/submit",
            headers={"Authorization": f"Bearer {manager_token}"},
        )
        assert mgr_submit.status_code == 403

        # 5. Owner submits application
        submit_res = client.post(
            f"/api/v1/businesses/{biz_id}/onboarding/submit",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert submit_res.status_code == 200
        assert submit_res.json()["onboarding_status"] == "submitted"

        # Non-admin cannot access admin verification endpoints
        assert (
            client.get(
                "/api/v1/admin/businesses",
                headers={"Authorization": f"Bearer {owner_token}"},
            ).status_code
            == 403
        )

        # 6. Admin lists pending applications & inspects documents
        pending = client.get(
            "/api/v1/admin/businesses?onboarding_status=submitted",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert pending.status_code == 200
        pending_payload = pending.json()
        assert pending_payload["total"] == 1
        assert pending_payload["page"] == 1
        assert pending_payload["total_pages"] == 1
        assert len(pending_payload["items"]) == 1
        assert pending_payload["items"][0]["document_count"] == 1

        # Admin can generate presigned download URL for submitted document
        admin_dl = client.get(
            f"/api/v1/documents/{doc_id}/download-url",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert admin_dl.status_code == 200

        # Admin marks under_review
        under_rev = client.post(
            f"/api/v1/admin/businesses/{biz_id}/review",
            json={"decision": "under_review"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert under_rev.status_code == 200
        assert under_rev.json()["business"]["onboarding_status"] == "under_review"

        # Rejecting without a reason fails validation (422)
        bad_reject = client.post(
            f"/api/v1/admin/businesses/{biz_id}/review",
            json={"decision": "rejected"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert bad_reject.status_code == 422

        # 7. Admin rejects with reason
        reject_res = client.post(
            f"/api/v1/admin/businesses/{biz_id}/review",
            json={
                "decision": "rejected",
                "rejection_reason": "GST certificate image is blurred; please upload a clear PDF.",
            },
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert reject_res.status_code == 200
        assert reject_res.json()["business"]["onboarding_status"] == "rejected"
        assert "blurred" in reject_res.json()["business"]["rejection_reason"]

        # 8. Business uploads PDF and resubmits -> Admin approves
        reupload = client.post(
            f"/api/v1/businesses/{biz_id}/documents",
            data={"document_type": "tax_certificate"},
            files={"file": ("gst_clear.pdf", b"%PDF-1.4\n%clear", "application/pdf")},
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert reupload.status_code == 201

        resubmit = client.post(
            f"/api/v1/businesses/{biz_id}/onboarding/submit",
            headers={"Authorization": f"Bearer {owner_token}"},
        )
        assert resubmit.status_code == 200
        assert resubmit.json()["onboarding_status"] == "submitted"

        approve = client.post(
            f"/api/v1/admin/businesses/{biz_id}/review",
            json={"decision": "approved"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert approve.status_code == 200
        detail = approve.json()
        assert detail["business"]["onboarding_status"] == "approved"
        assert detail["business"]["rejection_reason"] is None
        assert all(d["review_status"] == "approved" for d in detail["documents"])

        actions = [entry["action"] for entry in detail["audit_history"]]
        assert "onboarding_approved" in actions
        assert "onboarding_rejected" in actions
        assert "onboarding_submitted" in actions
        assert "document_uploaded" in actions
    finally:
        app.dependency_overrides.pop(get_storage_service, None)
