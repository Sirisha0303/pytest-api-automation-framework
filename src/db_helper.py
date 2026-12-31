from __future__ import annotations

import sqlite3
from typing import Any


class OrderFlowDBHelper:
    """Direct SQLite reader for cross-layer API <-> Database reconciliation tests."""

    def __init__(self, db_path: str):
        self.db_path = db_path

    def _query_one(self, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def _query_all(self, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_inventory(self, sku: str) -> dict[str, Any] | None:
        return self._query_one("SELECT * FROM inventory WHERE sku = ?", (sku,))

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        return self._query_one("SELECT * FROM orders WHERE order_id = ?", (order_id,))

    def get_payment(self, order_id: str) -> dict[str, Any] | None:
        return self._query_one("SELECT * FROM payments WHERE order_id = ?", (order_id,))

    def count_payments_for_order(self, order_id: str) -> int:
        row = self._query_one("SELECT COUNT(*) AS cnt FROM payments WHERE order_id = ?", (order_id,))
        return int(row["cnt"]) if row else 0

    def get_refund(self, order_id: str) -> dict[str, Any] | None:
        return self._query_one("SELECT * FROM refunds WHERE order_id = ?", (order_id,))

    def get_events(self, order_id: str) -> list[dict[str, Any]]:
        return self._query_all(
            "SELECT id, order_id, event_type, detail, created_at FROM order_events WHERE order_id = ? ORDER BY id ASC",
            (order_id,),
        )
