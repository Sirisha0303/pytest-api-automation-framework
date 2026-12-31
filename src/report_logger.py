from __future__ import annotations

import html
import logging
from typing import Any

logger = logging.getLogger("orderflow.audit")


class TestAuditLog:
    """Collects structured inputs, validation steps, and outcomes rendered inside pytest-html."""

    def __init__(self) -> None:
        self.scenario_text: str = ""
        self.metadata: list[tuple[str, str]] = []
        self.steps: list[tuple[str, str, str]] = []  # (step_name, detail, status)

    def scenario(self, description: str) -> None:
        self.scenario_text = description
        logger.info("SCENARIO: %s", description)

    def data(self, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            rendered = "None" if value is None else str(value)
            self.metadata.append((key, rendered))
            logger.info("DATA | %s = %s", key, rendered)

    def step(self, title: str, detail: str, status: str = "VERIFIED") -> None:
        self.steps.append((title, detail, status))
        logger.info("[%s] %s -> %s", status, title, detail)

    def to_html(self) -> str:
        if not (self.scenario_text or self.metadata or self.steps):
            return ""

        parts = ['<div class="of-card">']
        if self.scenario_text:
            parts.append(
                f'<div class="of-scenario"><strong>Scenario:</strong> {html.escape(self.scenario_text)}</div>'
            )

        if self.metadata:
            chips = "".join(
                f'<span class="of-chip"><span class="of-chip-k">{html.escape(k)}:</span> '
                f'<span class="of-chip-v">{html.escape(v)}</span></span>'
                for k, v in self.metadata
            )
            parts.append(f'<div class="of-meta">{chips}</div>')

        if self.steps:
            rows = []
            for idx, (title, detail, st) in enumerate(self.steps, 1):
                badge_cls = "of-badge-pass" if st.upper() in ("VERIFIED", "PASS", "OK") else "of-badge-info"
                rows.append(
                    "<tr>"
                    f'<td class="of-step-num">{idx}</td>'
                    f'<td class="of-step-title">{html.escape(title)}</td>'
                    f'<td class="of-step-detail">{html.escape(detail)}</td>'
                    f'<td><span class="of-badge {badge_cls}">{html.escape(st)}</span></td>'
                    "</tr>"
                )
            parts.append(
                '<table class="of-steps">'
                "<thead><tr><th>#</th><th>Validation Step</th><th>Actual / Expected Details</th><th>Status</th></tr></thead>"
                f'<tbody>{"".join(rows)}</tbody>'
                "</table>"
            )
        parts.append("</div>")
        return "".join(parts)
