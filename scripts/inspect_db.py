"""Inspect rows stored in reports/orderflow_test.db after a pytest run.

Usage:
    python scripts/inspect_db.py                 # Show summary & rows from all 5 tables
    python scripts/inspect_db.py ORD-XXXXXXXXXX  # Show full audit trail for one specific Order ID
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "reports" / "orderflow_test.db"
TABLES = ["inventory", "orders", "payments", "refunds", "order_events"]


def print_table(title: str, rows: list[sqlite3.Row]) -> None:
    print(f"\n=== {title} ({len(rows)} row(s)) ===")
    if not rows:
        print("  (empty)")
        return
    cols = list(rows[0].keys())
    widths = {c: max(len(c), *(len(str(r[c])) for r in rows)) for c in cols}
    header = " | ".join(c.ljust(widths[c]) for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    print("  " + header)
    print("  " + sep)
    for r in rows:
        print("  " + " | ".join(str(r[c]).ljust(widths[c]) for c in cols))


def main() -> None:
    if not DB_PATH.exists():
        print(f"Database file not found at {DB_PATH}")
        print("Run pytest first (e.g., pytest -n auto --env=dev) to generate and populate it.")
        sys.exit(1)

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        if len(sys.argv) > 1:
            order_id = sys.argv[1].strip()
            print(f"Inspecting single Order ID: {order_id} (DB: {DB_PATH})")
            order_rows = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchall()
            print_table("orders", order_rows)
            if order_rows:
                sku = order_rows[0]["sku"]
                print_table("inventory (for SKU)", conn.execute("SELECT * FROM inventory WHERE sku = ?", (sku,)).fetchall())
            print_table("payments", conn.execute("SELECT * FROM payments WHERE order_id = ?", (order_id,)).fetchall())
            print_table("refunds", conn.execute("SELECT * FROM refunds WHERE order_id = ?", (order_id,)).fetchall())
            print_table("order_events", conn.execute("SELECT * FROM order_events WHERE order_id = ? ORDER BY id ASC", (order_id,)).fetchall())
        else:
            print(f"Inspecting all tables in: {DB_PATH}")
            for tbl in TABLES:
                rows = conn.execute(f"SELECT * FROM {tbl}").fetchall()
                print_table(tbl, rows)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
