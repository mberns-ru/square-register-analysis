"""Turning values into display text."""

from __future__ import annotations

import html

from utils.constants import METRIC_LABEL, MONEY_METRICS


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


def heading(name: object) -> str:
    """A column heading as people read it: "net_sales" -> "Net sales", "daypart" -> "Daypart". Headings already
    written for people ("Net sales", "Payment ID", "August 2026") are left as they are."""
    if not isinstance(name, str):
        return str(name)
    if name != name.lower():
        return name
    label = METRIC_LABEL.get(name) or name.replace("_", " ")
    return label[:1].upper() + label[1:]


def label(word: str | None) -> str:
    """A role or other code word shown to people: "owner" -> "Owner", "app_admin" -> "App admin"."""
    if not word:
        return ""
    w = str(word).replace("_", " ")
    return w[:1].upper() + w[1:]
