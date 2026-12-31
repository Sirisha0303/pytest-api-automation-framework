from __future__ import annotations

import pytest
from jsonschema import ValidationError as JsonSchemaValidationError
from pydantic import ValidationError as PydanticValidationError

from src.schemas import OrderSchema, assert_order_contract
from tests.conftest import load_yaml_data

TEST_DATA = load_yaml_data("order_test_data.yaml")


@pytest.mark.negative
def test_missing_bearer_token_returns_401(unauthenticated_client, fresh_product, audit_log):
    audit_log.scenario("Protected inventory endpoint must reject requests without an Authorization Bearer header")
    audit_log.data(endpoint=f"/api/v1/inventory/{fresh_product['sku']}", authorization_header="MISSING")

    resp = unauthenticated_client.get(f"/api/v1/inventory/{fresh_product['sku']}")
    assert resp.status_code == 401
    audit_log.step(
        "401 Unauthorized Enforced",
        f"Actual HTTP {resp.status_code} (expected 401) — server message: {resp.json().get('detail')}",
    )


@pytest.mark.negative
def test_invalid_bearer_token_returns_401(unauthenticated_client, fresh_product, audit_log):
    audit_log.scenario("Protected inventory endpoint must reject tampered or unrecognized Bearer tokens")
    audit_log.data(endpoint=f"/api/v1/inventory/{fresh_product['sku']}", token="Bearer tampered-invalid-token")

    resp = unauthenticated_client.get(
        f"/api/v1/inventory/{fresh_product['sku']}",
        headers={"Authorization": "Bearer tampered-invalid-token"},
    )
    assert resp.status_code == 401
    audit_log.step(
        "Invalid Token Rejected",
        f"Actual HTTP {resp.status_code} (expected 401) — server message: {resp.json().get('detail')}",
    )


@pytest.mark.negative
def test_oversell_exceeding_stock_returns_409_conflict(api_client, db_helper, fresh_product, audit_log):
    requested_qty = fresh_product["available_qty"] + 5
    audit_log.scenario("Ordering more units than available inventory must fail with 409 Conflict without mutating stock")
    audit_log.data(sku=fresh_product["sku"], available_qty=fresh_product["available_qty"], requested_qty=requested_qty)

    resp = api_client.create_order(
        {
            "customer_email": "oversell@example.com",
            "sku": fresh_product["sku"],
            "quantity": requested_qty,
            "payment_token": "tok_visa_valid",
        }
    )
    assert resp.status_code == 409
    assert "Insufficient stock" in resp.json()["detail"]
    audit_log.step("Oversell Rejected (409 Conflict)", f"HTTP {resp.status_code} — {resp.json()['detail']}")

    db_inv = db_helper.get_inventory(fresh_product["sku"])
    assert db_inv["available_qty"] == 10
    assert db_inv["reserved_qty"] == 0
    audit_log.step(
        "SQLite Inventory Unchanged",
        f"DB available_qty={db_inv['available_qty']} (expected 10), reserved_qty={db_inv['reserved_qty']} (expected 0)",
    )


@pytest.mark.negative
def test_cannot_cancel_delivered_order_returns_409(api_client, env_config, fresh_product, audit_log):
    audit_log.scenario("State machine rule: an already DELIVERED order cannot be cancelled (must return 409 Conflict)")
    order_id = api_client.create_order(
        {
            "customer_email": "delivered@example.com",
            "sku": fresh_product["sku"],
            "quantity": 1,
            "payment_token": "tok_visa_valid",
        }
    ).json()["order_id"]
    api_client.poll_order_until_terminal(order_id, timeout_seconds=env_config["poll_timeout_seconds"])
    api_client.patch(f"/api/v1/orders/{order_id}/status", json={"status": "SHIPPED"})
    api_client.patch(f"/api/v1/orders/{order_id}/status", json={"status": "DELIVERED"})
    audit_log.data(order_id=order_id, current_status="DELIVERED", attempted_action="POST /cancel")
    audit_log.step("Precondition", f"Order {order_id} moved to DELIVERED state")

    cancel_resp = api_client.post(f"/api/v1/orders/{order_id}/cancel", json={"reason": "Too late"})
    assert cancel_resp.status_code == 409
    audit_log.step(
        "Illegal Cancel Blocked",
        f"HTTP {cancel_resp.status_code} (expected 409) — {cancel_resp.json().get('detail')}",
    )


@pytest.mark.negative
def test_cannot_ship_cancelled_order_returns_409(api_client, env_config, fresh_product, audit_log):
    audit_log.scenario("State machine rule: a CANCELLED order cannot transition to SHIPPED (must return 409 Conflict)")
    order_id = api_client.create_order(
        {
            "customer_email": "cancelled@example.com",
            "sku": fresh_product["sku"],
            "quantity": 1,
            "payment_token": "tok_visa_valid",
        }
    ).json()["order_id"]
    api_client.poll_order_until_terminal(order_id, timeout_seconds=env_config["poll_timeout_seconds"])
    api_client.post(f"/api/v1/orders/{order_id}/cancel", json={"reason": "Cancel before ship"})
    audit_log.data(order_id=order_id, current_status="CANCELLED", attempted_status="SHIPPED")
    audit_log.step("Precondition", f"Order {order_id} moved to CANCELLED state")

    ship_resp = api_client.patch(f"/api/v1/orders/{order_id}/status", json={"status": "SHIPPED"})
    assert ship_resp.status_code == 409
    audit_log.step(
        "Illegal Shipment Blocked",
        f"HTTP {ship_resp.status_code} (expected 409) — {ship_resp.json().get('detail')}",
    )


@pytest.mark.negative
@pytest.mark.parametrize(
    "case",
    TEST_DATA["invalid_order_inputs"],
    ids=[c["case_id"] for c in TEST_DATA["invalid_order_inputs"]],
)
def test_invalid_order_inputs_rejected(api_client, fresh_product, case, audit_log):
    sku = fresh_product["sku"] if case["use_valid_sku"] else case["sku"]
    audit_log.scenario(case["expected_reason"])
    audit_log.data(
        case_id=case["case_id"],
        sku=sku,
        quantity=case["quantity"],
        promo_code=case["promo_code"],
        expected_http=case["expected_status"],
    )

    resp = api_client.create_order(
        {
            "customer_email": "negative@example.com",
            "sku": sku,
            "quantity": case["quantity"],
            "promo_code": case["promo_code"],
            "payment_token": "tok_visa_valid",
        }
    )
    assert resp.status_code == case["expected_status"]
    detail = resp.json().get("detail")
    audit_log.step(
        "Input Validation Check",
        f"Sent sku={sku}, qty={case['quantity']}, promo={case['promo_code']} -> Actual HTTP {resp.status_code} (expected {case['expected_status']}); server detail={detail}",
    )


@pytest.mark.negative
def test_nonexistent_order_id_returns_404(api_client, audit_log):
    fake_id = "ORD-0000000000"
    audit_log.scenario("Querying a non-existent Order ID must return 404 Not Found")
    audit_log.data(order_id=fake_id)

    resp = api_client.get(f"/api/v1/orders/{fake_id}")
    assert resp.status_code == 404
    audit_log.step("404 Not Found Verified", f"GET /api/v1/orders/{fake_id} -> HTTP {resp.status_code}; detail={resp.json().get('detail')}")


@pytest.mark.negative
@pytest.mark.parametrize(
    "case_desc,bad_payload",
    [
        ("Missing required Order fields (only order_id & status sent)", {"order_id": "ORD-1234567890", "status": "CONFIRMED"}),
        (
            "Invalid order_id regex format ('BAD-FORMAT' instead of ORD-XXXXXXXXXX)",
            {
                "order_id": "BAD-FORMAT",
                "idempotency_key": None,
                "customer_email": "a@b.com",
                "sku": "SKU-1234",
                "quantity": 1,
                "unit_price": 10.0,
                "subtotal": 10.0,
                "discount_amount": 0.0,
                "total_amount": 10.0,
                "promo_code": None,
                "status": "CONFIRMED",
                "payment_token": "tok_123",
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            },
        ),
        (
            "Negative quantity (-2) violates minimum=1 contract rule",
            {
                "order_id": "ORD-ABCDEF1234",
                "idempotency_key": None,
                "customer_email": "a@b.com",
                "sku": "SKU-1234",
                "quantity": -2,
                "unit_price": 10.0,
                "subtotal": 10.0,
                "discount_amount": 0.0,
                "total_amount": 10.0,
                "promo_code": None,
                "status": "CONFIRMED",
                "payment_token": "tok_123",
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            },
        ),
        (
            "Unknown status enum value ('UNKNOWN_STATE') outside allowed lifecycle states",
            {
                "order_id": "ORD-ABCDEF1234",
                "idempotency_key": None,
                "customer_email": "a@b.com",
                "sku": "SKU-1234",
                "quantity": 1,
                "unit_price": 10.0,
                "subtotal": 10.0,
                "discount_amount": 0.0,
                "total_amount": 10.0,
                "promo_code": None,
                "status": "UNKNOWN_STATE",
                "payment_token": "tok_123",
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-01-01T00:00:00Z",
            },
        ),
    ],
    ids=["missing_required_fields", "invalid_order_id_pattern", "negative_quantity", "invalid_status_enum"],
)
def test_order_contract_validator_rejects_malformed_payload(case_desc, bad_payload, audit_log):
    audit_log.scenario(f"Offline schema guard check: {case_desc}")
    audit_log.data(tested_order_id=bad_payload.get("order_id"), tested_status=bad_payload.get("status"), tested_qty=bad_payload.get("quantity"))

    with pytest.raises((JsonSchemaValidationError, PydanticValidationError)) as js_err:
        assert_order_contract(bad_payload)
    audit_log.step("JSON Schema Validator Rejected Payload", str(js_err.value).splitlines()[0])

    with pytest.raises(PydanticValidationError) as pd_err:
        OrderSchema.model_validate(bad_payload)
    audit_log.step("Pydantic v2 Model Rejected Payload", str(pd_err.value).splitlines()[0])
