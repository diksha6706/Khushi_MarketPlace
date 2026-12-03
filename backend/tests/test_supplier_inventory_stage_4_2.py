"""Stage 4.2: Supplier Diamond Inventory Management backend API & security tests."""

import uuid

from tests.test_security_phase_d import (
    _create_admin_token,
    _register_and_login,
    _sample_diamond_payload,
    _setup_approved_supplier,
)


def test_supplier_inventory_single_fetch_origin_and_escaped_search_filters(
    isolated_client, db_session
):
    """Single-diamond GET, Natural vs Lab-Grown filter, and escaped SKU/title search."""
    admin_token = _create_admin_token(isolated_client, db_session, email="inv_adm@khushi.in")
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="inv_sup@khushi.in",
        legal_name="Inv Filter Jewels",
        display_name="Inv Filter",
        admin_token=admin_token,
    )

    nat = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={
            **_sample_diamond_payload("NAT-101"),
            "title": "1.50ct D VVS1 Natural Round",
            "origin_type": "natural",
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert nat.status_code == 201
    nat_id = nat.json()["id"]

    lab = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={
            **_sample_diamond_payload("LAB-202"),
            "title": "2.00ct E IF Lab Emerald",
            "origin_type": "lab_grown",
            "shape": "emerald",
            "cut": None,
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert lab.status_code == 201

    # Single-diamond GET
    single = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{nat_id}",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert single.status_code == 200
    assert single.json()["sku"] == "NAT-101"

    # Origin filtering
    nat_list = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds?origin_type=natural",
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()
    assert nat_list["total"] == 1
    assert nat_list["items"][0]["sku"] == "NAT-101"

    lab_list = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds?origin_type=lab_grown",
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()
    assert lab_list["total"] == 1
    assert lab_list["items"][0]["sku"] == "LAB-202"

    # Search by SKU & escaped wildcard '%'
    q_match = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds?q=LAB-202",
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()
    assert q_match["total"] == 1
    assert q_match["items"][0]["sku"] == "LAB-202"

    pct_match = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds?q=%25",
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()
    assert pct_match["total"] == 0


def test_supplier_private_signed_urls_role_matrix_and_isolation(
    isolated_client, db_session
):
    """OWNER/MANAGER access private draft media/cert signed URLs; BUYER & outsiders blocked."""
    admin_token = _create_admin_token(isolated_client, db_session, email="priv_adm@khushi.in")
    owner_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="priv_owner@khushi.in",
        legal_name="Private Vault Ltd",
        display_name="Private Vault",
        admin_token=admin_token,
    )
    _, other_biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="priv_other@khushi.in",
        legal_name="Other Vault Ltd",
        display_name="Other Vault",
        admin_token=admin_token,
    )
    other_token, _ = _register_and_login(
        isolated_client, email="priv_outsider@khushi.in", role="supplier"
    )
    mgr_token, _ = _register_and_login(
        isolated_client, email="priv_mgr@khushi.in", role="supplier"
    )
    buyer_token, _ = _register_and_login(
        isolated_client, email="priv_buyer@khushi.in", role="supplier"
    )

    assert (
        isolated_client.post(
            f"/api/v1/businesses/{biz_id}/members",
            json={"email": "priv_mgr@khushi.in", "member_role": "manager"},
            headers={"Authorization": f"Bearer {owner_token}"},
        ).status_code
        == 201
    )
    assert (
        isolated_client.post(
            f"/api/v1/businesses/{biz_id}/members",
            json={"email": "priv_buyer@khushi.in", "member_role": "buyer"},
            headers={"Authorization": f"Bearer {owner_token}"},
        ).status_code
        == 201
    )

    d_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json=_sample_diamond_payload("PRIV-1"),
        headers={"Authorization": f"Bearer {mgr_token}"},
    )
    assert d_res.status_code == 201
    diamond_id = d_res.json()["id"]

    cert = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
        json={"lab_name": "GIA", "certificate_number": "GIA-PRIV-1"},
        headers={"Authorization": f"Bearer {mgr_token}"},
    ).json()
    cert_id = cert["id"]
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications/{cert_id}/file",
            files={"file": ("cert.pdf", b"%PDF-1.4\n%cert", "application/pdf")},
            headers={"Authorization": f"Bearer {mgr_token}"},
        ).status_code
        == 200
    )

    media_res = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
        data={"media_type": "image", "is_primary": "true", "sort_order": "0"},
        files={"file": ("photo.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32, "image/png")},
        headers={"Authorization": f"Bearer {mgr_token}"},
    )
    assert media_res.status_code == 201
    media_id = media_res.json()["id"]

    # Metadata endpoint never exposes storage_key or permanent URLs
    detail = isolated_client.get(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}",
        headers={"Authorization": f"Bearer {buyer_token}"},
    )
    assert detail.status_code == 200
    body = detail.json()
    assert "storage_key" not in str(body)
    assert body["certifications"][0]["download_url"] is None
    assert body["media"][0]["access_url"] is None

    # OWNER and MANAGER can fetch short-lived signed URLs for draft media & cert
    for tok in (owner_token, mgr_token):
        m_url = isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media/{media_id}/url",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert m_url.status_code == 200
        assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in m_url.json()["url"]

        c_url = isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications/{cert_id}/url",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert c_url.status_code == 200
        assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in c_url.json()["url"]

    # BUYER cannot fetch private cert or media signed URLs (403)
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications/{cert_id}/url",
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media/{media_id}/url",
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )

    # Outsider & cross-business blocked, and public routes still return 404 for draft
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}",
            headers={"Authorization": f"Bearer {other_token}"},
        ).status_code
        == 403
    )
    assert (
        isolated_client.get(
            f"/api/v1/suppliers/businesses/{other_biz_id}/diamonds/{diamond_id}",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == 403
    )
    assert isolated_client.get(f"/api/v1/diamonds/{diamond_id}/media/{media_id}/url").status_code == 404
    assert isolated_client.get(f"/api/v1/diamonds/{diamond_id}/certifications/{cert_id}/url").status_code == 404


def test_supplier_asset_deletion_db_first_and_storage_failure_reporting(
    isolated_client, db_session, storage_double, monkeypatch
):
    """Deleting draft media/cert commits DB first, reports 202 + warning on storage failure."""
    admin_token = _create_admin_token(isolated_client, db_session, email="del42_adm@khushi.in")
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="del42_sup@khushi.in",
        legal_name="Delete Asset Ltd",
        display_name="Delete Asset",
        admin_token=admin_token,
    )

    diamond_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json=_sample_diamond_payload("DEL-42"),
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]

    # Upload 2 media items -> delete 1 cleanly (200) -> simulate S3 failure on 2nd (202)
    m1 = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
        data={"media_type": "image", "is_primary": "true", "sort_order": "0"},
        files={"file": ("m1.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32, "image/png")},
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]
    m2 = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
        data={"media_type": "image", "is_primary": "false", "sort_order": "1"},
        files={"file": ("m2.png", b"\x89PNG\r\n\x1a\n" + b"1" * 32, "image/png")},
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]

    del1 = isolated_client.delete(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media/{m1}",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert del1.status_code == 200
    assert del1.json()["db_deleted"] is True
    assert del1.json()["storage_deleted"] is True
    assert del1.json()["warning"] is None

    def _fail_delete(*, storage_key: str):
        raise RuntimeError("Simulated S3 timeout during delete")

    monkeypatch.setattr(storage_double, "delete_object", _fail_delete)
    del2 = isolated_client.delete(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media/{m2}",
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert del2.status_code == 202
    assert del2.json()["db_deleted"] is True
    assert del2.json()["storage_deleted"] is False
    assert "orphan" in del2.json()["warning"].lower()

    # Cert deletion is blocked (409) once diamond is submitted (pending)
    cert_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications",
        json={"lab_name": "GIA", "certificate_number": "GIA-LOCK-42"},
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]
    assert (
        isolated_client.post(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/submit",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 200
    )
    assert (
        isolated_client.delete(
            f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/certifications/{cert_id}",
            headers={"Authorization": f"Bearer {sup_token}"},
        ).status_code
        == 409
    )


def test_supplier_cannot_self_publish_and_rejects_invalid_files_and_specs(
    isolated_client, db_session
):
    """Suppliers cannot self-publish Draft/Pending listings, and bad files/specs are rejected."""
    admin_token = _create_admin_token(isolated_client, db_session, email="val42_adm@khushi.in")
    sup_token, biz_id, _ = _setup_approved_supplier(
        isolated_client,
        db_session,
        email="val42_sup@khushi.in",
        legal_name="Validation House",
        display_name="Validation House",
        admin_token=admin_token,
    )

    # Round diamond without cut rejected (422)
    no_cut = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json={**_sample_diamond_payload("BAD-CUT"), "cut": None},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert no_cut.status_code == 422

    diamond_id = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds",
        json=_sample_diamond_payload("VALID-42"),
        headers={"Authorization": f"Bearer {sup_token}"},
    ).json()["id"]

    # Suppliers cannot self-publish via availability endpoint (409)
    self_pub = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/availability",
        json={"is_available": True},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert self_pub.status_code == 409

    # Spoofed/executable file rejected (400)
    bad_media = isolated_client.post(
        f"/api/v1/suppliers/businesses/{biz_id}/diamonds/{diamond_id}/media",
        data={"media_type": "image", "is_primary": "true", "sort_order": "0"},
        files={"file": ("malware.exe", b"MZ\x90\x00" + b"0" * 32, "application/octet-stream")},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert bad_media.status_code == 400
