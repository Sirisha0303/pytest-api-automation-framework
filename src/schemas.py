from __future__ import annotations

from typing import Literal

from jsonschema import validate as jsonschema_validate
from pydantic import BaseModel, ConfigDict, Field


class TokenResponseSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access_token: str = Field(min_length=10)
    token_type: Literal["bearer"]
    expires_in: int = Field(gt=0)


class ProductSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sku: str = Field(min_length=2)
    name: str = Field(min_length=1)
    unit_price: float = Field(gt=0)
    available_qty: int = Field(ge=0)
    reserved_qty: int = Field(ge=0)
    updated_at: str = Field(min_length=10)


class OrderSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(pattern=r"^ORD-[A-Z0-9]{10}$")
    idempotency_key: str | None
    customer_email: str = Field(pattern=r"^[^@]+@[^@]+\.[^@]+$")
    sku: str = Field(min_length=2)
    quantity: int = Field(gt=0)
    unit_price: float = Field(gt=0)
    subtotal: float = Field(gt=0)
    discount_amount: float = Field(ge=0)
    total_amount: float = Field(gt=0)
    promo_code: str | None
    status: Literal[
        "PENDING_PAYMENT",
        "PAYMENT_PROCESSING",
        "CONFIRMED",
        "PAYMENT_FAILED",
        "SHIPPED",
        "DELIVERED",
        "CANCELLED",
    ]
    payment_token: str = Field(min_length=3)
    created_at: str = Field(min_length=10)
    updated_at: str = Field(min_length=10)


class OrderEventSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int = Field(gt=0)
    order_id: str = Field(pattern=r"^ORD-[A-Z0-9]{10}$")
    event_type: str = Field(min_length=3)
    detail: str = Field(min_length=1)
    created_at: str = Field(min_length=10)


class RefundSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refund_id: str = Field(pattern=r"^REF-[A-Z0-9]{10}$")
    order_id: str = Field(pattern=r"^ORD-[A-Z0-9]{10}$")
    amount: float = Field(gt=0)
    reason: str = Field(min_length=3)
    status: Literal["PROCESSED"]
    created_at: str = Field(min_length=10)


ORDER_JSON_SCHEMA = {
    "type": "object",
    "required": [
        "order_id",
        "customer_email",
        "sku",
        "quantity",
        "unit_price",
        "subtotal",
        "discount_amount",
        "total_amount",
        "status",
        "payment_token",
        "created_at",
        "updated_at",
    ],
    "properties": {
        "order_id": {"type": "string", "pattern": "^ORD-[A-Z0-9]{10}$"},
        "idempotency_key": {"type": ["string", "null"]},
        "customer_email": {"type": "string", "minLength": 5},
        "sku": {"type": "string", "minLength": 2},
        "quantity": {"type": "integer", "minimum": 1},
        "unit_price": {"type": "number", "exclusiveMinimum": 0},
        "subtotal": {"type": "number", "exclusiveMinimum": 0},
        "discount_amount": {"type": "number", "minimum": 0},
        "total_amount": {"type": "number", "exclusiveMinimum": 0},
        "promo_code": {"type": ["string", "null"]},
        "status": {
            "type": "string",
            "enum": [
                "PENDING_PAYMENT",
                "PAYMENT_PROCESSING",
                "CONFIRMED",
                "PAYMENT_FAILED",
                "SHIPPED",
                "DELIVERED",
                "CANCELLED",
            ],
        },
        "payment_token": {"type": "string", "minLength": 3},
        "created_at": {"type": "string", "minLength": 10},
        "updated_at": {"type": "string", "minLength": 10},
    },
    "additionalProperties": False,
}


def assert_order_contract(payload: dict) -> OrderSchema:
    """Validate Order JSON against both JSON Schema and Pydantic v2 model."""
    jsonschema_validate(instance=payload, schema=ORDER_JSON_SCHEMA)
    return OrderSchema.model_validate(payload)
