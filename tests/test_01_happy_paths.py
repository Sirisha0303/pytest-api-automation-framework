from __future__ import annotations

import pytest

from src.schemas import (
    OrderEventSchema,
    ProductSchema,
    TokenResponseSchema,
    assert_order_contract,
)


@pytest.mark.smoke
def test_health_and_oauth2_token_contract(unauthenticated_client, env_config, audit_log):
    audit_log.scenario("Verify service health endpoint and OAuth2 client_credentials Bearer token issuance")
    audit_log.data(client_id=env_config["auth"]["client_id"], grant_type="client_credentials")

    health = unauthenticated_client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    audit_log.step("Health Check", f"GET /health -> HTTP {health.status_code}, payload={health.json()}")

    token_resp = unauthenticated_client.post(
        "/auth/token",
        json={
            "client_id": env_config["auth"]["client_id"],
            "client_secret": env_config["auth"]["client_secret"],
            "grant_type": "client_credentials",
        },
    )
    assert token_resp.status_code == 200
    token_obj = TokenResponseSchema.model_validate(token_resp.json())
    assert token_obj.token_type == "bearer"
    audit_log.step(
        "OAuth2 Token Contract",
        f"POST /auth/token -> HTTP 200, token_type={token_obj.token_type}, expires_in={token_obj.expires_in}s, token_prefix={token_obj.access_token[:12]}...",
    )


@pytest.mark.smoke
def test_inventory_product_contract(api_client, fresh_product, audit_log):
    audit_log.scenario("Verify seeded inventory SKU response matches strict Pydantic ProductSchema contract")
    audit_log.data(sku=fresh_product["sku"], unit_price=fresh_product["unit_price"], initial_stock=fresh_product["available_qty"])

    resp = api_client.get(f"/api/v1/inventory/{fresh_product['sku']}")
    assert resp.status_code == 200
    product = ProductSchema.model_validate(resp.json())
    assert product.sku == fresh_product["sku"]
    assert product.available_qty == 10
    assert product.reserved_qty == 0
    audit_log.step(
        "Inventory API & Schema",
        f"GET /api/v1/inventory/{product.sku} -> HTTP 200, available_qty={product.available_qty}, reserved_qty={product.reserved_qty}, unit_price=${product.unit_price:.2f}",
    )


@pytest.mark.smoke
def test_happy_path_order_confirmation_events_and_db_reconciliation(
    api_client, db_helper, env_config, fresh_product, audit_log
):
    audit_log.scenario(
        "End-to-end happy-path order: submit order -> poll async payment to CONFIRMED -> verify 5-step event sequence -> reconcile SQLite DB"
    )
    audit_log.data(
        sku=fresh_product["sku"],
        quantity=2,
        unit_price="$50.00",
        payment_token="tok_visa_valid",
    )

    create_resp = api_client.create_order(
        {
            "customer_email": "smoke.buyer@example.com",
            "sku": fresh_product["sku"],
            "quantity": 2,
            "payment_token": "tok_visa_valid",
        }
    )
    assert create_resp.status_code == 202
    initial = assert_order_contract(create_resp.json())
    assert initial.status == "PENDING_PAYMENT"
    audit_log.data(order_id=initial.order_id)
    audit_log.step(
        "Submit Order (202 Accepted)",
        f"order_id={initial.order_id}, initial_status={initial.status}, total=${initial.total_amount:.2f} (passed JSON Schema + Pydantic)",
    )

    final_payload = api_client.poll_order_until_terminal(
        initial.order_id,
        timeout_seconds=env_config["poll_timeout_seconds"],
        poll_interval=env_config["poll_interval_seconds"],
    )
    final_order = assert_order_contract(final_payload)
    assert final_order.status == "CONFIRMED"
    assert final_order.total_amount == 100.00
    audit_log.step(
        "Poll Async Payment Status",
        f"order_id={final_order.order_id} reached terminal status={final_order.status}, total=${final_order.total_amount:.2f}",
    )

    events_resp = api_client.get(f"/api/v1/orders/{final_order.order_id}/events")
    assert events_resp.status_code == 200
    events = [OrderEventSchema.model_validate(e) for e in events_resp.json()["events"]]
    actual_seq = [e.event_type for e in events]
    expected_seq = [
        "OrderCreated",
        "InventoryReserved",
        "PaymentProcessing",
        "PaymentSucceeded",
        "OrderConfirmed",
    ]
    assert actual_seq == expected_seq
    audit_log.step("Event Audit Sequence", " -> ".join(actual_seq))

    inv_api = ProductSchema.model_validate(api_client.get(f"/api/v1/inventory/{fresh_product['sku']}").json())
    assert inv_api.available_qty == 8
    assert inv_api.reserved_qty == 0

    db_order = db_helper.get_order(final_order.order_id)
    db_payment = db_helper.get_payment(final_order.order_id)
    db_inv = db_helper.get_inventory(fresh_product["sku"])
    assert db_order["status"] == "CONFIRMED"
    assert db_order["total_amount"] == 100.00
    assert db_payment["status"] == "CAPTURED"
    assert db_payment["amount"] == 100.00
    assert db_inv["available_qty"] == 8
    assert db_inv["reserved_qty"] == 0
    audit_log.step(
        "SQLite DB Reconciliation",
        f"orders.status={db_order['status']} (${db_order['total_amount']:.2f}), "
        f"payments.status={db_payment['status']} (payment_id={db_payment['payment_id']}), "
        f"inventory.available_qty={db_inv['available_qty']} (10 -> 8), reserved_qty={db_inv['reserved_qty']}",
    )
