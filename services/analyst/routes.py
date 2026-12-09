"""Where to look next: the dashboard pages that show an analyst answer in full.

Worked out from the metric calls the answer made (not from the model's prose), so a link always matches the numbers:
refunds go to Refunds, items and categories to Items, weekday / hour / daypart / month patterns to Seasonality, and
totals, trends and unusual days to Overview. Each route carries the dates the calls covered, so the page can open on
the same period.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date

MAX_ROUTES = 2

_CALL = re.compile(r"^(\w+)\((.*)\)$")
_ARG = re.compile(r"(\w+)=([^,]*)")


@dataclass(frozen=True)
class Route:
    page: str   # key of the app's pages dict, e.g. "Refunds"
    start: date
    end: date


def parse_call(text: str) -> tuple[str, dict[str, str]] | None:
    """`metric_by(metric=net_sales, start=2024-11-01, ...)` (services.metrics.fmt_call) -> name and arguments."""
    m = _CALL.match(text.strip())
    if not m:
        return None
    return m.group(1), {k: v.strip().strip("'\"") for k, v in _ARG.findall(m.group(2))}


def page_for(name: str, args: dict[str, str]) -> str:
    by, metric = args.get("by", ""), args.get("metric", "")
    if name == "refunds_by_reason" or metric == "refunds":
        return "Refunds"
    if name in ("top_items", "item_movers") or by in ("item", "category") or metric == "units":
        return "Items"
    if by in ("weekday", "hour", "daypart", "month"):
        return "Seasonality"
    return "Overview"


def _dates(args: dict[str, str]) -> list[date]:
    out = []
    for k in ("start", "end", "a_start", "a_end", "b_start", "b_end"):
        try:
            out.append(date.fromisoformat(args[k]))
        except (KeyError, ValueError):
            pass
    return out


def routes(calls: list[str]) -> list[Route]:
    """Up to MAX_ROUTES pages, the one most of the calls point to first, each with the dates those calls covered."""
    pages: Counter[str] = Counter()
    spans: dict[str, list[date]] = {}
    for c in calls:
        parsed = parse_call(c)
        if parsed is None:
            continue
        page = page_for(*parsed)
        pages[page] += 1
        spans.setdefault(page, []).extend(_dates(parsed[1]))
    return [Route(p, min(spans[p]), max(spans[p])) for p, _ in pages.most_common() if spans[p]][:MAX_ROUTES]
