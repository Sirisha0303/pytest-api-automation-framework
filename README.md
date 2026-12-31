# OrderFlow — REST API E2E Test Automation Framework (`pytest`, Pydantic & GitHub Actions)

![API Tests CI](https://github.com/Sirisha0303/pytest-api-automation-framework/actions/workflows/api-tests.yml/badge.svg)

A production-style, multi-layer REST API End-to-End Test Automation Framework built with **Python, pytest, Pydantic v2 / JSON Schema, SQLite DB Reconciliation, Docker, and GitHub Actions**, inspired by the automation project I worked on at Nokia.

This repository includes a self-contained Order, Payment & Inventory Fulfillment microservice backed by SQLite, so the test suite verifies real-world distributed workflows end to end.

## Architecture Under Test

```text
pytest Framework (tests/ + src/)
  1. OAuth2 Auth        -> POST /auth/token (Bearer token issuance & 401 enforcement)
  2. Inventory API      -> POST/GET /api/v1/inventory (atomic stock reservation & oversell protection)
  3. Async Order Engine -> POST /api/v1/orders (202 Accepted -> polling PENDING_PAYMENT -> CONFIRMED / PAYMENT_FAILED)
                        -> Idempotency-Key deduplication, promo-code pricing, ship/deliver, cancel & refund
  4. Event Audit Trail  -> GET /api/v1/orders/{id}/events (ordered async event-sequence assertions)
  5. Direct SQLite DB   -> src/db_helper.py cross-checks API responses against persisted DB tables
```

## Key Automation Capabilities
- **Sectioned HTML Execution Reports (`pytest-html`)**: Groups tests into **Happy Paths (Smoke)**, **Order Lifecycles & Business Rules**, and **Negative & Security Scenarios**, with expandable step-by-step validation logs (`order_id`, `sku`, `promo_code`, API responses, event sequences, and DB audit results).
- **Multi-Layer E2E Verification**: Validates HTTP status, strict **Pydantic v2 + JSON Schema** contracts, **async state-machine polling**, **ordered event-stream sequences**, and **direct SQLite DB reconciliation** (`inventory`, `orders`, `payments`, `refunds`, `order_events`).
- **Transactional Rollback & Idempotency Testing**: Verifies declined payments automatically release reserved inventory and duplicate `Idempotency-Key` checkouts never double-charge or oversell.
- **Parallel-Safe Test Isolation (`pytest-xdist`)**: Controller-managed server lifecycle (`conftest.py`) + per-test isolated SKU fixtures allow deterministic parallel runs (`pytest -n auto`).
- **Containerized CI/CD**: GitHub Actions builds and executes the suite inside Docker across **Python 3.11 and 3.12**, archiving self-contained HTML reports.

## Run Locally
```bash
python -m venv .venv
# Windows cmd: .venv\Scripts\activate  |  PowerShell: .venv\Scripts\Activate.ps1  |  Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt

# Run full suite in parallel + generate sectioned HTML report
pytest -n auto --env=dev --html=reports/report.html --self-contained-html

# Inspect the persisted SQLite database from the run
python scripts/inspect_db.py
python scripts/inspect_db.py ORD-XXXXXXXXXX

# Run targeted suites
pytest -m smoke
pytest -m regression
pytest -m negative
```

## Run with Docker
```bash
docker build -t pytest-orderflow-runner .
docker run --rm -v "${PWD}/reports:/app/reports" pytest-orderflow-runner
```

## Sample Reports & CI Run
[Pytest HTML Report](docs/pytest-report.png)

[OrderLifecycle Report](docs/OrderLifecycle.png)  
[HappyPath Scenario Report](docs/HappyPath.png)  
[Negetive Scenarios Report](docs/NegetiveScenarios.png)

[GitHub Actions Matrix CI](docs/github-actions-ci.png)
