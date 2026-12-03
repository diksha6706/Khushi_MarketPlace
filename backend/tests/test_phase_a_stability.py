"""Phase A stability, performance, S3 caching, sync upload, and admin pagination tests."""

from concurrent.futures import ThreadPoolExecutor
import inspect
from unittest.mock import MagicMock

import boto3
from botocore.exceptions import ClientError
import pytest

from app.api.v1 import diamonds as diamonds_api
from app.api.v1 import documents as documents_api
from app.api.v1 import suppliers as suppliers_api
from app.core.config import Settings
from app.core.storage import (
    S3StorageService,
    clear_storage_service_cache,
    get_storage_service,
)
from tests.test_security_phase_d import (
    _create_admin_token,
    _register_and_login,
    _sample_diamond_payload,
    _setup_approved_supplier,
)


def _make_storage_settings(*, bucket: str = "phase-a-bucket") -> Settings:
    return Settings(
        DATABASE_URL="postgresql://unused:unused@127.0.0.1:5432/khushi_marketplace_test",
        JWT_SECRET_KEY="phase_a_unit_test_secret_key_with_sufficient_length",
        S3_ENDPOINT_URL="http://127.0.0.1:9000",
        S3_BUCKET_NAME=bucket,
        S3_ACCESS_KEY="test-access",
        S3_SECRET_KEY="test-secret",
        S3_REGION="ap-south-1",
    )


def test_storage_service_cached_per_worker_and_bucket_init_once(monkeypatch):
    """S3 client is reused per worker, head_bucket runs once, and NoSuchBucket retries once."""
    clear_storage_service_cache()
    created_clients = []

    def fake_boto3_client(*args, **kwargs):
        client = MagicMock()
        created_clients.append((args, kwargs, client))
        return client

    monkeypatch.setattr(boto3, "client", fake_boto3_client)

    try:
        s1 = _make_storage_settings(bucket="bucket-one")
        svc_a = get_storage_service(settings=s1)
        svc_b = get_storage_service(settings=s1)
        assert svc_a is svc_b
        assert len(created_clients) == 1

        # Distinct bucket/config creates a distinct cached service instance
        s2 = _make_storage_settings(bucket="bucket-two")
        svc_c = get_storage_service(settings=s2)
        assert svc_c is not svc_a
        assert len(created_clients) == 2

        # Multiple uploads invoke head_bucket only once (initial verification)
        client_a = created_clients[0][2]
        svc_a.put_private_object(
            storage_key="k1.pdf", content=b"%PDF-1.4\n1", content_type="application/pdf"
        )
        svc_a.put_private_object(
            storage_key="k2.pdf", content=b"%PDF-1.4\n2", content_type="application/pdf"
        )
        svc_a.put_private_object(
            storage_key="k3.pdf", content=b"%PDF-1.4\n3", content_type="application/pdf"
        )
        assert client_a.head_bucket.call_count == 1
        assert client_a.put_object.call_count == 3

        # Simulate bucket deleted externally: one controlled NoSuchBucket retry succeeds
        client_a.put_object.side_effect = [
            ClientError({"Error": {"Code": "NoSuchBucket"}}, "PutObject"),
            None,
        ]
        svc_a.put_private_object(
            storage_key="k4.pdf", content=b"%PDF-1.4\n4", content_type="application/pdf"
        )
        assert client_a.head_bucket.call_count == 2
        assert client_a.put_object.call_count == 5

        # Subsequent uploads skip head_bucket again after recovery
        client_a.put_object.side_effect = None
        svc_a.put_private_object(
            storage_key="k5.pdf", content=b"%PDF-1.4\n5", content_type="application/pdf"
        )
        assert client_a.head_bucket.call_count == 2

        # If NoSuchBucket persists on the single retry, raise 503 cleanly (no infinite retry)
        client_a.put_object.side_effect = ClientError(
            {"Error": {"Code": "NoSuchBucket"}}, "PutObject"
        )
        with pytest.raises(Exception) as exc_info:
            svc_a.put_private_object(
                storage_key="k6.pdf", content=b"%PDF-1.4\n6", content_type="application/pdf"
            )
        assert getattr(exc_info.value, "status_code", None) == 503
        assert client_a.put_object.call_count == 8  # 6 + 2 (initial + 1 controlled retry)
    finally:
        clear_storage_service_cache()


def test_bucket_creation_race_already_owned_handled_idempotently(monkeypatch):
    """Concurrent BucketAlreadyOwnedByYou/BucketAlreadyExists responses succeed safely."""
    mock_client = MagicMock()
    mock_client.head_bucket.side_effect = ClientError(
        {"Error": {"Code": "404"}}, "HeadBucket"
    )
    mock_client.create_bucket.side_effect = ClientError(
        {"Error": {"Code": "BucketAlreadyOwnedByYou"}}, "CreateBucket"
    )
    settings = _make_storage_settings(bucket="race-bucket")
    svc = S3StorageService(settings=settings, client=mock_client)

    svc.put_private_object(
        storage_key="race.pdf", content=b"%PDF-1.4\nrace", content_type="application/pdf"
    )
    mock_client.head_bucket.assert_called_once()
    mock_client.create_bucket.assert_called_once()
    mock_client.put_object.assert_called_once()


def test_upload_routes_are_sync_and_handle_concurrent_requests_safely(
    isolated_client, db_session
):
    """Upload endpoints run in sync threadpool without blocking health or validation."""
    for fn in (
        documents_api.upload_document,
        suppliers_api.upload_kyc_document,
        diamonds_api.upload_certification_file,
        diamonds_api.upload_media,
    ):
        assert not inspect.iscoroutinefunction(fn)

    admin_token = _create_admin_token(
        isolated_client, db_session, email="pa_up_adm@khushi.in"
    )
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="pa_up_sup@khushi.in",
        legal_name="Phase A Gems",
        display_name="Phase A Gems",
        admin_token=admin_token,
    )

    create_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json=_sample_diamond_payload("PA-UP-01"),
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert create_res.status_code == 201
    diamond_id = create_res.json()["id"]

    # Oversized media still fails cleanly with 413 after sync bounded read
    oversized = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (10 * 1024 * 1024 + 64))
    too_big = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
        data={"media_type": "image", "is_primary": "false", "sort_order": "0"},
        files={"file": ("huge.png", oversized, "image/png")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert too_big.status_code == 413

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32

    def upload_one(idx: int):
        return isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
            data={
                "media_type": "image",
                "is_primary": "false",
                "sort_order": str(idx),
            },
            files={"file": (f"stone-{idx}.png", png_bytes, "image/png")},
            headers={"Authorization": f"Bearer {sup_token}"},
        )

    def ping_health():
        return isolated_client.get("/api/v1/health")

    with ThreadPoolExecutor(max_workers=4) as pool:
        up_futures = [pool.submit(upload_one, i) for i in range(3)]
        health_future = pool.submit(ping_health)

    for f in up_futures:
        assert f.result().status_code == 201
    assert health_future.result().status_code == 200


def test_admin_users_businesses_and_suppliers_pagination_and_rbac(
    isolated_client, db_session
):
    """Admin user, business, and supplier list endpoints support deterministic pagination."""
    admin_token = _create_admin_token(
        isolated_client, db_session, email="pa_page_adm@khushi.in"
    )

    sup_tokens_and_biz = []
    for idx in range(1, 4):
        tok, _ = _register_and_login(
            isolated_client,
            email=f"pa_sup_{idx}@khushi.in",
            full_name=f"Supplier {idx}",
            role="supplier",
        )
        biz = isolated_client.post(
            "/api/v1/businesses",
            json={
                "account_type": "supplier",
                "legal_name": f"Phase A House {idx}",
                "country": "IN",
                "default_currency": "INR",
            },
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert biz.status_code == 201
        biz_id = biz.json()["id"]

        prof = isolated_client.put(
            f"/api/v1/suppliers/businesses/{biz_id}/profile",
            json={
                "display_name": f"Phase A Display {idx}",
                "years_in_business": 10,
                "origin_hub": "Mumbai",
                "registration_number": f"REG-PA-{idx}",
                "tax_id": f"27PA000{idx}Z1",
                "contact_email": f"desk{idx}@khushi.in",
                "contact_phone": "+919820000001",
                "address_line1": "BDB Tower",
                "city": "Mumbai",
            },
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert prof.status_code == 200
        sup_tokens_and_biz.append((tok, biz_id))

    # Also register 1 customer for RBAC + user count check (total users = 1 admin + 3 suppliers + 1 customer = 5)
    cust_token, _ = _register_and_login(
        isolated_client,
        email="pa_cust@khushi.in",
        full_name="Phase A Customer",
        role="customer",
    )

    # Non-admin blocked
    for path in ("/api/v1/admin/users", "/api/v1/admin/businesses", "/api/v1/admin/suppliers"):
        assert (
            isolated_client.get(
                path, headers={"Authorization": f"Bearer {cust_token}"}
            ).status_code
            == 403
        )

    # /admin/users pagination (5 total -> page 1 size 2, page 2 size 2, page 3 size 2)
    u_p1 = isolated_client.get(
        "/api/v1/admin/users?page=1&page_size=2",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    u_p2 = isolated_client.get(
        "/api/v1/admin/users?page=2&page_size=2",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    u_p3 = isolated_client.get(
        "/api/v1/admin/users?page=3&page_size=2",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert u_p1.status_code == 200 and u_p2.status_code == 200 and u_p3.status_code == 200
    assert u_p1.json()["total"] == 5
    assert u_p1.json()["total_pages"] == 3
    all_user_ids = (
        [u["id"] for u in u_p1.json()["items"]]
        + [u["id"] for u in u_p2.json()["items"]]
        + [u["id"] for u in u_p3.json()["items"]]
    )
    assert len(all_user_ids) == 5
    assert len(set(all_user_ids)) == 5

    # /admin/businesses pagination (3 total -> page_size=2 gives 2 + 1)
    b_p1 = isolated_client.get(
        "/api/v1/admin/businesses?page=1&page_size=2",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    b_p2 = isolated_client.get(
        "/api/v1/admin/businesses?page=2&page_size=2",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert b_p1.status_code == 200 and b_p2.status_code == 200
    assert b_p1.json()["total"] == 3
    assert b_p1.json()["total_pages"] == 2
    assert len(b_p1.json()["items"]) == 2
    assert len(b_p2.json()["items"]) == 1
    assert b_p1.json()["items"][0]["id"] != b_p2.json()["items"][0]["id"]

    # /admin/suppliers pagination with status filter
    s_p1 = isolated_client.get(
        "/api/v1/admin/suppliers?verification_status=pending&page=1&page_size=2",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    s_p2 = isolated_client.get(
        "/api/v1/admin/suppliers?verification_status=pending&page=2&page_size=2",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert s_p1.status_code == 200 and s_p2.status_code == 200
    assert s_p1.json()["total"] == 3
    assert s_p1.json()["total_pages"] == 2
    assert len(s_p1.json()["items"]) == 2
    assert len(s_p2.json()["items"]) == 1
    assert s_p1.json()["items"][0]["id"] != s_p2.json()["items"][0]["id"]
