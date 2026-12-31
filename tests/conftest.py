from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
import requests
import yaml

from src.client import OrderFlowClient
from src.db_helper import OrderFlowDBHelper
from src.report_logger import TestAuditLog

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_FILE = ROOT_DIR / "reports" / "orderflow_test.db"
_SERVER_PROC: subprocess.Popen | None = None

SECTION_ORDER = [
    "Happy Paths (Smoke)",
    "Order Lifecycles & Business Rules",
    "Negative & Security Scenarios",
]


def _section_for_nodeid(nodeid: str) -> str:
    if "test_01_happy_paths" in nodeid:
        return "Happy Paths (Smoke)"
    if "test_02_order_lifecycles" in nodeid:
        return "Order Lifecycles & Business Rules"
    if "test_03_negative_scenarios" in nodeid:
        return "Negative & Security Scenarios"
    return "Other Tests"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--env",
        action="store",
        default="dev",
        choices=["dev", "staging"],
        help="Target environment config under config/<env>.yaml",
    )


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_health(base_url: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            resp = requests.get(f"{base_url}/health", timeout=1.0)
            if resp.status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(0.15)
    raise RuntimeError(f"OrderFlow API server did not become healthy at {base_url}/health within {timeout}s")


def pytest_configure(config: pytest.Config) -> None:
    """Start one shared OrderFlow FastAPI server backed by reports/orderflow_test.db."""
    global _SERVER_PROC
    if hasattr(config, "workerinput") or os.getenv("ORDERFLOW_EXTERNAL_SERVER") == "1":
        return

    DEFAULT_DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    # Reset DB cleanly at the start of each test run, and keep it afterward so you can inspect stored rows!
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(DEFAULT_DB_FILE) + suffix)
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"

    os.environ["ORDERFLOW_BASE_URL"] = base_url
    os.environ["ORDERFLOW_DB_PATH"] = str(DEFAULT_DB_FILE)

    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT_DIR) + os.pathsep + env.get("PYTHONPATH", "")

    _SERVER_PROC = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.server:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    _wait_for_health(base_url)


def pytest_unconfigure(config: pytest.Config) -> None:
    global _SERVER_PROC
    if hasattr(config, "workerinput"):
        return
    if _SERVER_PROC is not None:
        _SERVER_PROC.terminate()
        try:
            _SERVER_PROC.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _SERVER_PROC.kill()
        _SERVER_PROC = None


# ------------------ pytest-html Custom Report Sections & Details ------------------


def pytest_html_report_title(report) -> None:
    report.title = "OrderFlow — REST API E2E Test Execution Report"


def pytest_html_results_table_header(cells) -> None:
    cells.insert(1, '<th class="sortable" data-column-type="section">Section</th>')


def pytest_html_results_table_row(report, cells) -> None:
    section = _section_for_nodeid(report.nodeid)
    cells.insert(1, f'<td class="col-section" data-section="{section}">{section}</td>')


def pytest_html_results_summary(prefix, summary, postfix) -> None:
    prefix.append(
        """
        <style>
          html, body {
            background: #ffffff !important;
            color: #1e293b !important;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif !important;
            max-width: 1360px;
            margin: 0 auto !important;
            padding: 16px 24px !important;
            box-sizing: border-box;
          }
          h1, h2 { color: #0f172a !important; }
          #results-table {
            width: 100% !important;
            table-layout: auto !important;
            border-collapse: collapse;
          }
          #results-table th:nth-child(1), #results-table td.col-result { width: 8%; white-space: nowrap; }
          #results-table th:nth-child(2), #results-table td.col-section { width: 23%; white-space: nowrap; color: #334155 !important; }
          #results-table th:nth-child(3), #results-table td.col-testId { width: 56%; color: #0f172a !important; }
          #results-table th:nth-child(4), #results-table td.col-duration { width: 8%; white-space: nowrap; text-align: right; color: #475569 !important; }
          #results-table th:nth-child(5), #results-table td.col-links { width: 5%; white-space: nowrap; }
          #results-table tbody.results-table-row tr.collapsible { background: #ffffff; }
          #results-table tbody.results-table-row tr.collapsible:hover { background: #f8fafc; }
          .of-card {
            max-width: 100%;
            box-sizing: border-box;
            background: #f8fafc;
            border: 1px solid #dbe4f0;
            border-radius: 6px;
            padding: 12px 14px;
            margin: 6px 0 10px 0;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
            font-size: 13px;
            color: #1e293b;
          }
          .of-scenario {
            margin-bottom: 8px;
            font-size: 13.5px;
            color: #0f172a;
          }
          .of-meta {
            display: flex;
            flex-wrap: wrap;
            gap: 6px;
            margin-bottom: 10px;
          }
          .of-chip {
            background: #eef2ff;
            border: 1px solid #c7d2fe;
            border-radius: 4px;
            padding: 2px 8px;
            font-size: 12px;
            font-family: Consolas, Monaco, monospace;
          }
          .of-chip-k { font-weight: 600; color: #3730a3; }
          .of-chip-v { color: #1e293b; }
          .of-steps {
            width: 100%;
            border-collapse: collapse;
            background: #ffffff;
            border: 1px solid #e2e8f0;
          }
          .of-steps th {
            background: #1f2d3d;
            color: #ffffff;
            text-align: left;
            padding: 6px 10px;
            font-size: 12px;
          }
          .of-steps td {
            padding: 6px 10px;
            border-top: 1px solid #e2e8f0;
            vertical-align: top;
            font-size: 12.5px;
          }
          .of-step-num { width: 28px; color: #64748b; font-weight: 600; }
          .of-step-title { width: 24%; font-weight: 600; color: #0f172a; }
          .of-step-detail { font-family: Consolas, Monaco, monospace; font-size: 12px; color: #334155; word-break: break-word; }
          .of-steps th:last-child, .of-steps td:last-child { width: 88px; text-align: center; }
          .of-badge {
            display: inline-block;
            padding: 2px 7px;
            border-radius: 10px;
            font-size: 11px;
            font-weight: 700;
            letter-spacing: 0.3px;
          }
          .of-badge-pass { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
          .of-badge-info { background: #e0f2fe; color: #075985; border: 1px solid #7dd3fc; }
          .of-section-bar td {
            background: #1f2d3d !important;
            color: #ffffff !important;
            font-weight: 700;
            font-size: 13.5px;
            padding: 9px 12px !important;
            letter-spacing: 0.2px;
          }
          .of-section-count {
            float: right;
            font-weight: 600;
            font-size: 12px;
            background: rgba(255, 255, 255, 0.16);
            padding: 2px 9px;
            border-radius: 10px;
          }
          .of-overview {
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
            margin: 10px 0 12px 0;
          }
          .of-overview-pill {
            background: #f1f5f9;
            border: 1px solid #cbd5e1;
            border-left: 4px solid #1f2d3d;
            border-radius: 5px;
            padding: 8px 12px;
            font-size: 12.5px;
            cursor: pointer;
          }
          .of-overview-pill.active {
            background: #e0f2fe;
            border-color: #0284c7;
            border-left-color: #0284c7;
          }
          .col-section { font-weight: 600; color: #334155; white-space: nowrap; }
          /* Expandable details area styling */
          td.extra { padding: 8px 14px !important; }
        </style>
        <div id="of-section-overview" class="of-overview"></div>
        <script>
          (function () {
            const SECTION_ORDER = [
              "Happy Paths (Smoke)",
              "Order Lifecycles & Business Rules",
              "Negative & Security Scenarios"
            ];
            let activeSection = "ALL";

            function groupRowsBySection() {
              const table = document.getElementById("results-table");
              if (!table) return;

              // Remove previously inserted section header tbodies
              table.querySelectorAll("tbody.of-section-header").forEach((el) => el.remove());

              const tbodies = Array.from(table.querySelectorAll("tbody.results-table-row"));
              if (!tbodies.length) return;

              const buckets = {};
              tbodies.forEach((tb) => {
                const secCell = tb.querySelector("td.col-section");
                const sec = secCell ? secCell.textContent.trim() : "Other Tests";
                if (!buckets[sec]) buckets[sec] = [];
                buckets[sec].push(tb);
              });

              const orderedSections = [
                ...SECTION_ORDER.filter((s) => buckets[s]),
                ...Object.keys(buckets).filter((s) => !SECTION_ORDER.includes(s))
              ];

              // Build clickable overview pills once
              const overview = document.getElementById("of-section-overview");
              if (overview && !overview.dataset.built) {
                overview.dataset.built = "1";
                const total = tbodies.length;
                const makePill = (label, key, count) => {
                  const div = document.createElement("div");
                  div.className = "of-overview-pill" + (key === "ALL" ? " active" : "");
                  div.innerHTML = "<strong>" + label + "</strong> (" + count + ")";
                  div.addEventListener("click", () => {
                    activeSection = key;
                    overview.querySelectorAll(".of-overview-pill").forEach((p) => p.classList.remove("active"));
                    div.classList.add("active");
                    groupRowsBySection();
                  });
                  overview.appendChild(div);
                };
                makePill("All Sections", "ALL", total);
                orderedSections.forEach((sec) => makePill(sec, sec, buckets[sec].length));
              }

              const colCount = table.querySelectorAll("thead th").length || 5;

              orderedSections.forEach((sec) => {
                const rows = buckets[sec];
                const visible = activeSection === "ALL" || activeSection === sec;
                const passedCount = rows.filter((tb) => {
                  const res = tb.querySelector("td.col-result");
                  return res && res.textContent.trim().toLowerCase() === "passed";
                }).length;

                const hdrBody = document.createElement("tbody");
                hdrBody.className = "of-section-header";
                hdrBody.style.display = visible ? "" : "none";
                hdrBody.innerHTML =
                  '<tr class="of-section-bar"><td colspan="' + colCount + '">' +
                  sec +
                  '<span class="of-section-count">' + passedCount + ' / ' + rows.length + ' passed</span>' +
                  "</td></tr>";
                table.appendChild(hdrBody);

                rows.forEach((tb) => {
                  tb.style.display = visible ? "" : "none";
                  // Ensure extra row colspan spans all columns cleanly
                  const extraTd = tb.querySelector("td.extra");
                  if (extraTd) extraTd.setAttribute("colspan", String(colCount));
                  table.appendChild(tb);
                });
              });
            }

            let isGrouping = false;
            function safeGroup() {
              if (isGrouping) return;
              isGrouping = true;
              try { groupRowsBySection(); } finally { isGrouping = false; }
            }

            function initObserver() {
              safeGroup();
              const obs = new MutationObserver(() => {
                const tbl = document.getElementById("results-table");
                if (tbl && !tbl.querySelector("tbody.of-section-header") && tbl.querySelector("tbody.results-table-row")) {
                  safeGroup();
                }
              });
              obs.observe(document.body, { childList: true, subtree: true });
            }

            if (document.readyState === "loading") {
              window.addEventListener("DOMContentLoaded", () => setTimeout(initObserver, 30));
            } else {
              setTimeout(initObserver, 30);
            }
            window.addEventListener("load", () => setTimeout(safeGroup, 50));
          })();
        </script>
        """
    )


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when == "call":
        audit_log = item.funcargs.get("audit_log") if hasattr(item, "funcargs") else None
        if audit_log is not None:
            card_html = audit_log.to_html()
            if card_html:
                pytest_html = item.config.pluginmanager.getplugin("html")
                if pytest_html is not None:
                    extras = list(getattr(report, "extras", []))
                    extras.append(pytest_html.extras.html(card_html))
                    report.extras = extras


# ------------------ Fixtures ------------------


@pytest.fixture
def audit_log() -> TestAuditLog:
    """Per-test structured logger that embeds inputs + step validations into report.html."""
    return TestAuditLog()


@pytest.fixture(scope="session")
def env_config(request: pytest.FixtureRequest) -> dict[str, Any]:
    env_name = request.config.getoption("--env")
    config_file = ROOT_DIR / "config" / f"{env_name}.yaml"
    with config_file.open("r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)

    if os.getenv("ORDERFLOW_BASE_URL"):
        cfg["base_url"] = os.environ["ORDERFLOW_BASE_URL"]
    elif os.getenv("API_BASE_URL"):
        cfg["base_url"] = os.environ["API_BASE_URL"]
    return cfg


@pytest.fixture(scope="session")
def auth_token(env_config: dict[str, Any]) -> str:
    client = OrderFlowClient(
        base_url=env_config["base_url"],
        timeout=env_config.get("timeout_seconds", 10),
        retry_cfg=env_config.get("retries"),
    )
    try:
        resp = client.authenticate(
            client_id=env_config["auth"]["client_id"],
            client_secret=env_config["auth"]["client_secret"],
        )
        assert resp.status_code == 200, f"Auth failed: {resp.status_code} {resp.text}"
        return resp.json()["access_token"]
    finally:
        client.close()


@pytest.fixture(scope="session")
def api_client(env_config: dict[str, Any], auth_token: str):
    client = OrderFlowClient(
        base_url=env_config["base_url"],
        timeout=env_config.get("timeout_seconds", 10),
        retry_cfg=env_config.get("retries"),
        token=auth_token,
    )
    yield client
    client.close()


@pytest.fixture(scope="session")
def unauthenticated_client(env_config: dict[str, Any]):
    client = OrderFlowClient(
        base_url=env_config["base_url"],
        timeout=env_config.get("timeout_seconds", 10),
        retry_cfg=env_config.get("retries"),
    )
    yield client
    client.close()


@pytest.fixture(scope="session")
def db_helper() -> OrderFlowDBHelper:
    db_path = os.getenv("ORDERFLOW_DB_PATH", str(DEFAULT_DB_FILE))
    return OrderFlowDBHelper(db_path)


@pytest.fixture
def fresh_product(api_client: OrderFlowClient) -> dict[str, Any]:
    """Creates an isolated SKU per test so parallel pytest-xdist workers never collide."""
    sku = f"SKU-{uuid.uuid4().hex[:8].upper()}"
    payload = {
        "sku": sku,
        "name": f"Wireless Headset {sku}",
        "unit_price": 50.00,
        "available_qty": 10,
    }
    resp = api_client.post("/api/v1/inventory", json=payload)
    assert resp.status_code == 201, f"Failed to seed product: {resp.status_code} {resp.text}"
    return resp.json()


def load_yaml_data(filename: str) -> dict[str, Any]:
    data_file = ROOT_DIR / "data" / filename
    with data_file.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)
