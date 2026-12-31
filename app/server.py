from __future__ import annotations

import asyncio
import secrets
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

from app.db import DB_LOCK, append_event, get_connection, init_db, row_to_dict, utc_now

VALID_CLIENTS = {
    "orderflow-qa-client": "orderflow-dev-secret",
}
PROMO_DISCOUNTS = {
    "SAVE10": 0.10,
    "SAVE20": 0.20,
}
ACTIVE_TOKENS: set[str] = set()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="OrderFlow E-Commerce Fulfillment API", version="1.0.0", lifespan=lifespan)


class TokenRequest(BaseModel):
    client_id: str
    client_secret: str
    grant_type: str = "client_credentials"


class CreateProductRequest(BaseModel):
    sku: str = Field(min_length=2)
    name: str = Field(min_length=1)
    unit_price: float = Field(gt=0)
    available_qty: int = Field(ge=0)


class CreateOrderRequest(BaseModel):
    customer_email: str = Field(pattern=r"^[^@]+@[^@]+\.[^@]+$")
    sku: str = Field(min_length=2)
    quantity: int = Field(gt=0)
    promo_code: str | None = None
    payment_token: str = Field(min_length=3)


class UpdateOrderStatusRequest(BaseModel):
    status: str


class CancelOrderRequest(BaseModel):
    reason: str = Field(default="Customer requested cancellation", min_length=3)


def require_bearer_token(authorization: str | None = Header(default=None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or malformed Bearer token",
        )
    token = authorization.split(" ", 1)[1].strip()
    if not token or token not in ACTIVE_TOKENS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Bearer token",
        )
    return token


async def process_order_payment(order_id: str) -> None:
    """Simulates asynchronous payment gateway processing with rollback on decline."""
    await asyncio.sleep(0.15)
    with DB_LOCK:
        conn = get_connection()
        try:
            order = row_to_dict(conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone())
            if not order or order["status"] != "PENDING_PAYMENT":
                return
            now = utc_now()
            conn.execute("UPDATE orders SET status = ?, updated_at = ? WHERE order_id = ?", ("PAYMENT_PROCESSING", now, order_id))
            conn.execute("UPDATE payments SET status = ?, updated_at = ? WHERE order_id = ?", ("PROCESSING", now, order_id))
            append_event(conn, order_id, "PaymentProcessing", "Submitted charge to payment gateway")
            conn.commit()
        finally:
            conn.close()

    await asyncio.sleep(0.15)
    with DB_LOCK:
        conn = get_connection()
        try:
            order = row_to_dict(conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone())
            if not order or order["status"] != "PAYMENT_PROCESSING":
                return
            now = utc_now()
            if order["payment_token"] == "tok_declined":
                conn.execute("UPDATE orders SET status = ?, updated_at = ? WHERE order_id = ?", ("PAYMENT_FAILED", now, order_id))
                conn.execute("UPDATE payments SET status = ?, updated_at = ? WHERE order_id = ?", ("DECLINED", now, order_id))
                conn.execute(
                    "UPDATE inventory SET available_qty = available_qty + ?, reserved_qty = reserved_qty - ?, updated_at = ? WHERE sku = ?",
                    (order["quantity"], order["quantity"], now, order["sku"]),
                )
                append_event(conn, order_id, "PaymentFailed", "Payment gateway declined token")
                append_event(conn, order_id, "InventoryReleased", f"Released {order['quantity']} unit(s) of {order['sku']}")
            else:
                conn.execute("UPDATE orders SET status = ?, updated_at = ? WHERE order_id = ?", ("CONFIRMED", now, order_id))
                conn.execute("UPDATE payments SET status = ?, updated_at = ? WHERE order_id = ?", ("CAPTURED", now, order_id))
                conn.execute(
                    "UPDATE inventory SET reserved_qty = reserved_qty - ?, updated_at = ? WHERE sku = ?",
                    (order["quantity"], now, order["sku"]),
                )
                append_event(conn, order_id, "PaymentSucceeded", f"Captured {order['total_amount']:.2f}")
                append_event(conn, order_id, "OrderConfirmed", "Order confirmed for warehouse fulfillment")
            conn.commit()
        finally:
            conn.close()


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "orderflow"}


@app.post("/auth/token")
def issue_token(payload: TokenRequest) -> dict[str, Any]:
    if payload.grant_type != "client_credentials":
        raise HTTPException(status_code=400, detail="Unsupported grant_type")
    expected_secret = VALID_CLIENTS.get(payload.client_id)
    if not expected_secret or expected_secret != payload.client_secret:
        raise HTTPException(status_code=401, detail="Invalid client credentials")
    token = f"of_tok_{secrets.token_hex(24)}"
    ACTIVE_TOKENS.add(token)
    return {"access_token": token, "token_type": "bearer", "expires_in": 3600}


@app.post("/api/v1/inventory", status_code=201)
def create_product(payload: CreateProductRequest, _: str = Depends(require_bearer_token)) -> dict[str, Any]:
    now = utc_now()
    with DB_LOCK:
        conn = get_connection()
        try:
            existing = conn.execute("SELECT sku FROM inventory WHERE sku = ?", (payload.sku,)).fetchone()
            if existing:
                raise HTTPException(status_code=409, detail=f"SKU {payload.sku} already exists")
            conn.execute(
                "INSERT INTO inventory (sku, name, unit_price, available_qty, reserved_qty, updated_at) VALUES (?, ?, ?, ?, 0, ?)",
                (payload.sku, payload.name, round(payload.unit_price, 2), payload.available_qty, now),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM inventory WHERE sku = ?", (payload.sku,)).fetchone()
            return dict(row)
        finally:
            conn.close()


@app.get("/api/v1/inventory/{sku}")
def get_product(sku: str, _: str = Depends(require_bearer_token)) -> dict[str, Any]:
    with DB_LOCK:
        conn = get_connection()
        try:
            row = conn.execute("SELECT * FROM inventory WHERE sku = ?", (sku,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail=f"SKU {sku} not found")
            return dict(row)
        finally:
            conn.close()


@app.post("/api/v1/orders", status_code=202)
def create_order(
    payload: CreateOrderRequest,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    _: str = Depends(require_bearer_token),
) -> dict[str, Any]:
    if payload.promo_code is not None and payload.promo_code not in PROMO_DISCOUNTS:
        raise HTTPException(status_code=422, detail=f"Invalid promo code: {payload.promo_code}")

    with DB_LOCK:
        conn = get_connection()
        try:
            if idempotency_key:
                existing = conn.execute("SELECT * FROM orders WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
                if existing:
                    return dict(existing)

            product = row_to_dict(conn.execute("SELECT * FROM inventory WHERE sku = ?", (payload.sku,)).fetchone())
            if not product:
                raise HTTPException(status_code=404, detail=f"SKU {payload.sku} not found")

            if product["available_qty"] < payload.quantity:
                raise HTTPException(
                    status_code=409,
                    detail=f"Insufficient stock for {payload.sku}: requested {payload.quantity}, available {product['available_qty']}",
                )

            subtotal = round(product["unit_price"] * payload.quantity, 2)
            discount_pct = PROMO_DISCOUNTS.get(payload.promo_code or "", 0.0)
            discount_amount = round(subtotal * discount_pct, 2)
            total_amount = round(subtotal - discount_amount, 2)

            order_id = f"ORD-{uuid.uuid4().hex[:10].upper()}"
            payment_id = f"PAY-{uuid.uuid4().hex[:10].upper()}"
            now = utc_now()

            conn.execute(
                "UPDATE inventory SET available_qty = available_qty - ?, reserved_qty = reserved_qty + ?, updated_at = ? WHERE sku = ?",
                (payload.quantity, payload.quantity, now, payload.sku),
            )
            conn.execute(
                """
                INSERT INTO orders (
                    order_id, idempotency_key, customer_email, sku, quantity,
                    unit_price, subtotal, discount_amount, total_amount, promo_code,
                    status, payment_token, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order_id, idempotency_key, payload.customer_email, payload.sku, payload.quantity,
                    product["unit_price"], subtotal, discount_amount, total_amount, payload.promo_code,
                    "PENDING_PAYMENT", payload.payment_token, now, now,
                ),
            )
            conn.execute(
                "INSERT INTO payments (payment_id, order_id, amount, status, token, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (payment_id, order_id, total_amount, "PENDING", payload.payment_token, now),
            )
            append_event(conn, order_id, "OrderCreated", f"Created order for {payload.quantity}x {payload.sku}")
            append_event(conn, order_id, "InventoryReserved", f"Reserved {payload.quantity} unit(s) of {payload.sku}")
            conn.commit()
            order_row = dict(conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone())
        finally:
            conn.close()

    background_tasks.add_task(process_order_payment, order_id)
    return order_row


@app.get("/api/v1/orders/{order_id}")
def get_order(order_id: str, _: str = Depends(require_bearer_token)) -> dict[str, Any]:
    with DB_LOCK:
        conn = get_connection()
        try:
            row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail=f"Order {order_id} not found")
            return dict(row)
        finally:
            conn.close()


@app.patch("/api/v1/orders/{order_id}/status")
def update_order_status(
    order_id: str,
    payload: UpdateOrderStatusRequest,
    _: str = Depends(require_bearer_token),
) -> dict[str, Any]:
    allowed_transitions = {
        "CONFIRMED": {"SHIPPED"},
        "SHIPPED": {"DELIVERED"},
    }
    event_map = {
        "SHIPPED": ("OrderShipped", "Shipment handed to carrier"),
        "DELIVERED": ("OrderDelivered", "Package delivered to customer"),
    }
    target = payload.status.upper()
    with DB_LOCK:
        conn = get_connection()
        try:
            order = row_to_dict(conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone())
            if not order:
                raise HTTPException(status_code=404, detail=f"Order {order_id} not found")

            valid_next = allowed_transitions.get(order["status"], set())
            if target not in valid_next:
                raise HTTPException(
                    status_code=409,
                    detail=f"Illegal state transition from {order['status']} to {target}",
                )

            now = utc_now()
            conn.execute("UPDATE orders SET status = ?, updated_at = ? WHERE order_id = ?", (target, now, order_id))
            evt_name, evt_detail = event_map[target]
            append_event(conn, order_id, evt_name, evt_detail)
            conn.commit()
            return dict(conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone())
        finally:
            conn.close()


@app.post("/api/v1/orders/{order_id}/cancel")
def cancel_order(
    order_id: str,
    payload: CancelOrderRequest,
    _: str = Depends(require_bearer_token),
) -> dict[str, Any]:
    with DB_LOCK:
        conn = get_connection()
        try:
            order = row_to_dict(conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone())
            if not order:
                raise HTTPException(status_code=404, detail=f"Order {order_id} not found")

            if order["status"] != "CONFIRMED":
                raise HTTPException(
                    status_code=409,
                    detail=f"Only CONFIRMED orders can be cancelled (current status: {order['status']})",
                )

            now = utc_now()
            refund_id = f"REF-{uuid.uuid4().hex[:10].upper()}"
            conn.execute("UPDATE orders SET status = ?, updated_at = ? WHERE order_id = ?", ("CANCELLED", now, order_id))
            conn.execute("UPDATE payments SET status = ?, updated_at = ? WHERE order_id = ?", ("REFUNDED", now, order_id))
            conn.execute(
                "UPDATE inventory SET available_qty = available_qty + ?, updated_at = ? WHERE sku = ?",
                (order["quantity"], now, order["sku"]),
            )
            conn.execute(
                "INSERT INTO refunds (refund_id, order_id, amount, reason, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (refund_id, order_id, order["total_amount"], payload.reason, "PROCESSED", now),
            )
            append_event(conn, order_id, "OrderCancelled", payload.reason)
            append_event(conn, order_id, "InventoryReleased", f"Restored {order['quantity']} unit(s) of {order['sku']}")
            append_event(conn, order_id, "RefundProcessed", f"Issued refund {refund_id} for {order['total_amount']:.2f}")
            conn.commit()
            refund_row = dict(conn.execute("SELECT * FROM refunds WHERE refund_id = ?", (refund_id,)).fetchone())
            return {
                "order_id": order_id,
                "status": "CANCELLED",
                "refund": refund_row,
            }
        finally:
            conn.close()


@app.get("/api/v1/orders/{order_id}/events")
def get_order_events(order_id: str, _: str = Depends(require_bearer_token)) -> dict[str, Any]:
    with DB_LOCK:
        conn = get_connection()
        try:
            order = conn.execute("SELECT order_id FROM orders WHERE order_id = ?", (order_id,)).fetchone()
            if not order:
                raise HTTPException(status_code=404, detail=f"Order {order_id} not found")
            rows = conn.execute(
                "SELECT id, order_id, event_type, detail, created_at FROM order_events WHERE order_id = ? ORDER BY id ASC",
                (order_id,),
            ).fetchall()
            return {"order_id": order_id, "events": [dict(r) for r in rows]}
        finally:
            conn.close()
