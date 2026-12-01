"""Turning values into display text."""

from __future__ import annotations

import html

from utils.constants import MONEY_METRICS


def format_metric(metric: str, v: float | None) -> str:
    """Format a metric value: money metrics as dollars (average ticket with cents), others as counts."""
    if v is None:
        return "–"
    sign = "-" if v < 0 else ""
    if metric in MONEY_METRICS:
        return f"{sign}${abs(v):,.2f}" if metric == "avg_ticket" else f"{sign}${abs(v):,.0f}"
    return f"{v:,.0f}"


def esc(s: object) -> str:
    """HTML-escape any value for safe use inside markup."""
    return html.escape(str(s))
