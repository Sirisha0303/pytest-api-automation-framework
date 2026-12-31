from __future__ import annotations

import logging
import time
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

TERMINAL_PAYMENT_STATES = {"CONFIRMED", "PAYMENT_FAILED", "CANCELLED", "DELIVERED"}


class OrderFlowClient:
    """Reusable HTTP client with Bearer auth, retry/backoff, idempotency headers, and async polling."""

    def __init__(
        self,
        base_url: str,
        timeout: int = 10,
        retry_cfg: dict[str, Any] | None = None,
        token: str | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/json",
            "Content-Type": "application/json; charset=UTF-8",
        })
        if token:
            self.set_bearer_token(token)

        retry_cfg = retry_cfg or {}
        retry_strategy = Retry(
            total=retry_cfg.get("total", 3),
            backoff_factor=retry_cfg.get("backoff_factor", 0.3),
            status_forcelist=retry_cfg.get("status_forcelist", [429, 500, 502, 503, 504]),
            allowed_methods={"GET", "POST", "PUT", "PATCH", "DELETE"},
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

    def set_bearer_token(self, token: str) -> None:
        self.session.headers["Authorization"] = f"Bearer {token}"

    def _url(self, endpoint: str) -> str:
        return f"{self.base_url}/{endpoint.lstrip('/')}"

    def request(self, method: str, endpoint: str, **kwargs: Any) -> requests.Response:
        url = self._url(endpoint)
        kwargs.setdefault("timeout", self.timeout)
        logger.info("%s %s", method.upper(), url)
        response = self.session.request(method=method, url=url, **kwargs)
        logger.info("HTTP %s (%0.3fs) <- %s %s", response.status_code, response.elapsed.total_seconds(), method.upper(), endpoint)
        return response

    def get(self, endpoint: str, **kwargs: Any) -> requests.Response:
        return self.request("GET", endpoint, **kwargs)

    def post(self, endpoint: str, json: dict[str, Any] | None = None, **kwargs: Any) -> requests.Response:
        return self.request("POST", endpoint, json=json, **kwargs)

    def patch(self, endpoint: str, json: dict[str, Any] | None = None, **kwargs: Any) -> requests.Response:
        return self.request("PATCH", endpoint, json=json, **kwargs)

    def authenticate(self, client_id: str, client_secret: str) -> requests.Response:
        resp = self.post(
            "/auth/token",
            json={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "client_credentials",
            },
        )
        if resp.status_code == 200:
            self.set_bearer_token(resp.json()["access_token"])
        return resp

    def create_order(self, payload: dict[str, Any], idempotency_key: str | None = None) -> requests.Response:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        return self.post("/api/v1/orders", json=payload, headers=headers)

    def poll_order_until_terminal(
        self,
        order_id: str,
        timeout_seconds: float = 10.0,
        poll_interval: float = 0.15,
    ) -> dict[str, Any]:
        """Poll GET /api/v1/orders/{id} until async payment reaches a terminal state."""
        deadline = time.monotonic() + timeout_seconds
        last_payload: dict[str, Any] = {}
        while time.monotonic() < deadline:
            resp = self.get(f"/api/v1/orders/{order_id}")
            assert resp.status_code == 200, f"Unexpected status polling {order_id}: {resp.status_code} {resp.text}"
            last_payload = resp.json()
            if last_payload.get("status") in TERMINAL_PAYMENT_STATES:
                return last_payload
            time.sleep(poll_interval)
        raise TimeoutError(f"Order {order_id} did not reach terminal state within {timeout_seconds}s (last={last_payload})")

    def close(self) -> None:
        self.session.close()
