"""Tests for multi-user business accounts and membership permission enforcement."""


def _register_and_login(client, email: str, role: str = "customer", full_name: str = "Member User"):
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "BusinessPass1",
            "full_name": full_name,
            "role": role,
        },
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "BusinessPass1"},
    )
    assert login.status_code == 200
    return login.json()["access_token"], login.json()["user"]


def test_business_creation_role_compatibility(client):
    cust_token, _ = _register_and_login(client, "jeweller@khushi.in", role="customer")
    sup_token, _ = _register_and_login(client, "diamantaire@khushi.in", role="supplier")

    # Customer cannot create a supplier business
    bad_sup = client.post(
        "/api/v1/businesses",
        json={"account_type": "supplier", "legal_name": "Invalid Supplier"},
        headers={"Authorization": f"Bearer {cust_token}"},
    )
    assert bad_sup.status_code == 403

    # Supplier cannot create a B2B buyer business
    bad_buyer = client.post(
        "/api/v1/businesses",
        json={"account_type": "b2b_buyer", "legal_name": "Invalid Buyer"},
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert bad_buyer.status_code == 403

    # Valid business accounts succeed and set creator as Owner
    ok_buyer = client.post(
        "/api/v1/businesses",
        json={
            "account_type": "b2b_buyer",
            "legal_name": "Mehta Fine Jewels Pvt Ltd",
            "trade_name": "Mehta Jewels",
            "country": "IN",
            "default_currency": "INR",
        },
        headers={"Authorization": f"Bearer {cust_token}"},
    )
    assert ok_buyer.status_code == 201
    assert ok_buyer.json()["my_role"] == "owner"

    ok_sup = client.post(
        "/api/v1/businesses",
        json={
            "account_type": "supplier",
            "legal_name": "Kiran Exports LLP",
            "country": "IN",
            "default_currency": "INR",
        },
        headers={"Authorization": f"Bearer {sup_token}"},
    )
    assert ok_sup.status_code == 201
    assert ok_sup.json()["my_role"] == "owner"


def test_business_membership_permissions_and_last_owner_guard(client):
    owner_token, _ = _register_and_login(client, "owner@atelier.in", role="customer", full_name="Owner One")
    manager_token, _ = _register_and_login(client, "manager@atelier.in", role="customer", full_name="Manager One")
    buyer_token, _ = _register_and_login(client, "buyer@atelier.in", role="customer", full_name="Buyer One")
    outsider_token, _ = _register_and_login(client, "outsider@other.in", role="customer", full_name="Outsider")

    biz_res = client.post(
        "/api/v1/businesses",
        json={"account_type": "b2b_buyer", "legal_name": "Atelier Jewellers"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert biz_res.status_code == 201
    biz_id = biz_res.json()["id"]

    # Owner adds Manager and Buyer
    add_mgr = client.post(
        f"/api/v1/businesses/{biz_id}/members",
        json={"email": "manager@atelier.in", "member_role": "manager"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert add_mgr.status_code == 201
    mgr_membership_id = add_mgr.json()["id"]

    add_buyer = client.post(
        f"/api/v1/businesses/{biz_id}/members",
        json={"email": "buyer@atelier.in", "member_role": "buyer"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert add_buyer.status_code == 201
    buyer_membership_id = add_buyer.json()["id"]

    # Manager and Buyer can read members, Outsider gets 403
    assert (
        client.get(
            f"/api/v1/businesses/{biz_id}/members",
            headers={"Authorization": f"Bearer {manager_token}"},
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/businesses/{biz_id}/members",
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/businesses/{biz_id}/members",
            headers={"Authorization": f"Bearer {outsider_token}"},
        ).status_code
        == 403
    )

    # Manager and Buyer CANNOT add, modify, or remove members (Owner only)
    assert (
        client.post(
            f"/api/v1/businesses/{biz_id}/members",
            json={"email": "outsider@other.in", "member_role": "buyer"},
            headers={"Authorization": f"Bearer {manager_token}"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/businesses/{biz_id}/members/{buyer_membership_id}",
            json={"member_role": "manager"},
            headers={"Authorization": f"Bearer {buyer_token}"},
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v1/businesses/{biz_id}/members/{buyer_membership_id}",
            headers={"Authorization": f"Bearer {manager_token}"},
        ).status_code
        == 403
    )

    # Owner CAN update Manager -> Buyer and remove Buyer
    members = client.get(
        f"/api/v1/businesses/{biz_id}/members",
        headers={"Authorization": f"Bearer {owner_token}"},
    ).json()
    owner_membership_id = next(m["id"] for m in members if m["member_role"] == "owner")

    # Last active owner cannot be demoted or deleted
    demote_last = client.patch(
        f"/api/v1/businesses/{biz_id}/members/{owner_membership_id}",
        json={"member_role": "manager"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert demote_last.status_code == 400

    delete_last = client.delete(
        f"/api/v1/businesses/{biz_id}/members/{owner_membership_id}",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert delete_last.status_code == 400

    # Owner promotes manager -> owner, then removes buyer cleanly
    promote = client.patch(
        f"/api/v1/businesses/{biz_id}/members/{mgr_membership_id}",
        json={"member_role": "owner"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert promote.status_code == 200
    assert promote.json()["member_role"] == "owner"

    remove_buyer = client.delete(
        f"/api/v1/businesses/{biz_id}/members/{buyer_membership_id}",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert remove_buyer.status_code == 204
