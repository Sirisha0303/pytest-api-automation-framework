from __future__ import annotations

import uuid

import pytest

from src.schemas import RefundSchema, assert_order_contract
from tests.conftest import load_yaml_data

TEST_DATA = load_yaml_data("order_test_data.yaml")


@pytest.mark.regression
@pytest.mark.parametrize(
    "case",
    TEST_DATA["promo_order_cases"],
    ids=[c["case_id"] for c in TEST_DATA["promo_order_cases"]],
)
def test_order_pricing_and_promo_codes_data_driven(
    api_client, db_helper, env_config, fresh_product, case, audit_log
):
    audit_log.scenario(
        f"Validate promo code pricing ({case['promo_code'] or 'NO PROMO'} -> {case['expected_discount_pct']}% discount) across API & SQLite"
    )
    audit_log.data(
        case_id=case["case_id"],
        sku=fresh_product["sku"],
        quantity=case["quantity"],
        promo_code=case["promo_code"],
        customer_email=case["customer_email"],
    )

    resp = api_client.create_order(
        {
            "customer_email": case["customer_email"],
            "sku": fresh_product["sku"],
            "quantity": case["quantity"],
            "promo_code": case["promo_code"],
            "payment_token": case["payment_token"],
        }
    )
    assert resp.status_code == 202
    order_id = resp.json()["order_id"]
    audit_log.data(order_id=order_id)

    final = assert_order_contract(
        api_client.poll_order_until_terminal(
            order_id,
            timeout_seconds=env_config["poll_timeout_seconds"],
            poll_interval=env_config["poll_interval_seconds"],
        )
    )
    expected_subtotal = round(fresh_product["unit_price"] * case["quantity"], 2)
    expected_discount = round(expected_subtotal * (case["expected_discount_pct"] / 100.0), 2)
    expected_total = round(expected_subtotal - expected_discount, 2)

    assert final.status == "CONFIRMED"
    assert final.subtotal == expected_subtotal
    assert final.discount_amount == expected_discount
    assert final.total_amount == expected_total
    audit_log.step(
        "Promo Calculation & Confirmation",
        f"order_id={order_id}, promo={case['promo_code']} ({case['expected_discount_pct']}%), "
        f"subtotal=${final.subtotal:.2f}, discount=${final.discount_amount:.2f}, total=${final.total_amount:.2f} (expected ${expected_total:.2f})",
    )

    db_order = db_helper.get_order(order_id)
    db_inv = db_helper.get_inventory(fresh_product["sku"])
    expected_remaining = fresh_product["available_qty"] - case["quantity"]
    assert db_order["total_amount"] == expected_total
    assert db_inv["available_qty"] == expected_remaining
    audit_log.step(
        "SQLite DB Reconciliation",
        f"orders.total_amount=${db_order['total_amount']:.2f}, inventory.available_qty={db_inv['available_qty']} (expected {expected_remaining})",
    )


@pytest.mark.regression
def test_idempotency_key_prevents_duplicate_orders_and_charges(
    api_client, db_helper, env_config, fresh_product, audit_log
):
    idem_key = f"idem-{uuid.uuid4().hex[:12]}"
    audit_log.scenario("Duplicate checkout requests sharing the same Idempotency-Key must return one order and charge once")
    audit_log.data(sku=fresh_product["sku"], quantity=3, idempotency_key=idem_key)

    payload = {
        "customer_email": "idem.user@example.com",
        "sku": fresh_product["sku"],
        "quantity": 3,
        "payment_token": "tok_visa_valid",
    }

    first = api_client.create_order(payload, idempotency_key=idem_key)
    second = api_client.create_order(payload, idempotency_key=idem_key)

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["order_id"] == second.json()["order_id"]
    order_id = first.json()["order_id"]
    audit_log.data(order_id=order_id)
    audit_log.step(
        "Duplicate POST Deduplication",
        f"Request #1 order_id={first.json()['order_id']} == Request #2 order_id={second.json()['order_id']} (no duplicate order created)",
    )

    final = api_client.poll_order_until_terminal(order_id, timeout_seconds=env_config["poll_timeout_seconds"])
    assert final["status"] == "CONFIRMED"

    db_inv = db_helper.get_inventory(fresh_product["sku"])
    pay_count = db_helper.count_payments_for_order(order_id)
    assert db_inv["available_qty"] == 7
    assert pay_count == 1
    audit_log.step(
        "SQLite Single-Charge & Stock Audit",
        f"payments_count={pay_count} (expected 1), inventory.available_qty={db_inv['available_qty']} (deducted once: 10 -> 7)",
    )


@pytest.mark.regression
def test_full_fulfillment_lifecycle_ship_and_deliver(
    api_client, db_helper, env_config, fresh_product, audit_log
):
    audit_log.scenario("Full warehouse fulfillment lifecycle: PENDING_PAYMENT -> CONFIRMED -> SHIPPED -> DELIVERED")
    audit_log.data(sku=fresh_product["sku"], quantity=1)

    create_resp = api_client.create_order(
        {
            "customer_email": "fulfillment@example.com",
            "sku": fresh_product["sku"],
            "quantity": 1,
            "payment_token": "tok_visa_valid",
        }
    )
    order_id = create_resp.json()["order_id"]
    audit_log.data(order_id=order_id)
    assert api_client.poll_order_until_terminal(order_id, timeout_seconds=env_config["poll_timeout_seconds"])["status"] == "CONFIRMED"
    audit_log.step("Order Confirmed", f"order_id={order_id} polled to CONFIRMED")

    ship_resp = api_client.patch(f"/api/v1/orders/{order_id}/status", json={"status": "SHIPPED"})
    assert ship_resp.status_code == 200
    assert assert_order_contract(ship_resp.json()).status == "SHIPPED"
    audit_log.step("Transition to SHIPPED", f"PATCH /api/v1/orders/{order_id}/status -> HTTP 200, status=SHIPPED")

    deliver_resp = api_client.patch(f"/api/v1/orders/{order_id}/status", json={"status": "DELIVERED"})
    assert deliver_resp.status_code == 200
    assert assert_order_contract(deliver_resp.json()).status == "DELIVERED"
    audit_log.step("Transition to DELIVERED", f"PATCH /api/v1/orders/{order_id}/status -> HTTP 200, status=DELIVERED")

    db_status = db_helper.get_order(order_id)["status"]
    event_types = [e["event_type"] for e in db_helper.get_events(order_id)]
    assert db_status == "DELIVERED"
    assert event_types[-2:] == ["OrderShipped", "OrderDelivered"]
    audit_log.step("SQLite DB & Full Event Trail", f"DB status={db_status}; events={' -> '.join(event_types)}")


@pytest.mark.regression
def test_cancel_confirmed_order_issues_refund_and_restores_inventory(
    api_client, db_helper, env_config, fresh_product, audit_log
):
    audit_log.scenario("Cancel a CONFIRMED order -> verify refund issued, payment marked REFUNDED, and stock restored in SQLite")
    audit_log.data(sku=fresh_product["sku"], quantity=4, promo_code="SAVE10")

    create_resp = api_client.create_order(
        {
            "customer_email": "cancel.user@example.com",
            "sku": fresh_product["sku"],
            "quantity": 4,
            "promo_code": "SAVE10",
            "payment_token": "tok_visa_valid",
        }
    )
    order_id = create_resp.json()["order_id"]
    audit_log.data(order_id=order_id)
    confirmed = api_client.poll_order_until_terminal(order_id, timeout_seconds=env_config["poll_timeout_seconds"])
    assert confirmed["status"] == "CONFIRMED"
    assert db_helper.get_inventory(fresh_product["sku"])["available_qty"] == 6
    audit_log.step("Order Confirmed & Stock Deducted", f"order_id={order_id}, total=${confirmed['total_amount']:.2f}, available_qty=6")

    cancel_resp = api_client.post(f"/api/v1/orders/{order_id}/cancel", json={"reason": "Changed shipping address"})
    assert cancel_resp.status_code == 200
    body = cancel_resp.json()
    assert body["status"] == "CANCELLED"
    refund = RefundSchema.model_validate(body["refund"])
    assert refund.amount == confirmed["total_amount"]
    audit_log.data(refund_id=refund.refund_id)
    audit_log.step("Cancel & Refund API", f"status=CANCELLED, refund_id={refund.refund_id}, refunded_amount=${refund.amount:.2f}")

    assert db_helper.get_order(order_id)["status"] == "CANCELLED"
    assert db_helper.get_payment(order_id)["status"] == "REFUNDED"
    assert db_helper.get_refund(order_id)["amount"] == confirmed["total_amount"]
    assert db_helper.get_inventory(fresh_product["sku"])["available_qty"] == 10
    event_types = [e["event_type"] for e in db_helper.get_events(order_id)]
    assert event_types[-3:] == ["OrderCancelled", "InventoryReleased", "RefundProcessed"]
    audit_log.step(
        "SQLite Refund & Stock Restore Audit",
        f"orders=CANCELLED, payments=REFUNDED, refunds=${refund.amount:.2f}, inventory.available_qty=10 (restored 6 -> 10), tail_events={' -> '.join(event_types[-3:])}",
    )


@pytest.mark.regression
def test_declined_payment_rolls_back_reserved_inventory(
    api_client, db_helper, env_config, fresh_product, audit_log
):
    audit_log.scenario("Declined payment token (tok_declined) must transition order to PAYMENT_FAILED and roll back reserved stock")
    audit_log.data(sku=fresh_product["sku"], quantity=5, payment_token="tok_declined")

    create_resp = api_client.create_order(
        {
            "customer_email": "declined@example.com",
            "sku": fresh_product["sku"],
            "quantity": 5,
            "payment_token": "tok_declined",
        }
    )
    assert create_resp.status_code == 202
    order_id = create_resp.json()["order_id"]
    audit_log.data(order_id=order_id)
    audit_log.step("Order Submitted (Stock Held)", f"order_id={order_id}, HTTP 202, 5 units reserved pending payment")

    final = assert_order_contract(
        api_client.poll_order_until_terminal(order_id, timeout_seconds=env_config["poll_timeout_seconds"])
    )
    assert final.status == "PAYMENT_FAILED"
    audit_log.step("Async Payment Declined", f"order_id={order_id} polled to terminal status={final.status}")

    db_payment = db_helper.get_payment(order_id)
    db_inv = db_helper.get_inventory(fresh_product["sku"])
    assert db_payment["status"] == "DECLINED"
    assert db_inv["available_qty"] == 10
    assert db_inv["reserved_qty"] == 0
    event_types = [e["event_type"] for e in db_helper.get_events(order_id)]
    assert event_types == [
        "OrderCreated",
        "InventoryReserved",
        "PaymentProcessing",
        "PaymentFailed",
        "InventoryReleased",
    ]
    audit_log.step(
        "SQLite Transactional Rollback Verified",
        f"payments.status={db_payment['status']}, inventory.available_qty={db_inv['available_qty']} (all 5 units released), reserved_qty=0; events={' -> '.join(event_types)}",
    )
