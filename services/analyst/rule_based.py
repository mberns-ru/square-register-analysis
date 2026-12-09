"""The built-in planner: keyword and date parsing that maps a question to approved metric calls.

Used when no LLM is configured or every configured LLM fails. Like the LLM path, it can only read data through
services.metrics, and every Answer lists the calls it made.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

import pandas as pd

from services.analyst.answer import Answer
from services.metrics import Metrics, call, fmt_call
from utils.constants import DAYPART_HOURS, METRIC_LABEL
from utils.dates import Period, fmt_date, month_period, prev_period
from utils.formatting import format_metric

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS |= {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
MONTHS.pop("may", None)
MONTHS["may"] = 5

METRIC_WORDS = [
    ("refunds", ["refund", "returned", "return"]),
    ("tips", ["tip"]),
    ("avg_ticket", ["ticket", "average order", "avg order", "basket", "spend per"]),
    ("transactions", ["transaction", "orders", "customers", "traffic", "visits", "how many sales"]),
    ("units", ["units", "how many items", "quantity", "sold the most"]),
    ("discounts", ["discount"]),
    ("gross_sales", ["gross"]),
]
DIM_WORDS = [
    ("daypart", ["daypart", "time of day", "morning", "afternoon", "evening", "midday", "lunch rush"]),
    ("hour", ["hour", "hourly"]),
    ("weekday", ["weekday", "day of week", "day of the week", "which day"]),
    ("category", ["category", "categories"]),
    ("item", ["by item", "items", "product", "menu"]),
    ("month", ["by month", "monthly", "each month", "per month", "trend"]),
    ("week", ["by week", "weekly"]),
    ("dining_option", ["for here", "to go", "dine", "takeout", "dining"]),
]


def parse_periods(q: str, data_min: date, data_max: date) -> list[Period]:
    ql = q.lower()
    found: list[tuple[int, Period]] = []

    for m in re.finditer(r"\bq([1-4])\s*(?:of\s*)?(20\d\d)\b", ql):
        qn, y = int(m.group(1)), int(m.group(2))
        s = date(y, 3 * qn - 2, 1)
        e = date(y, 3 * qn, calendar.monthrange(y, 3 * qn)[1])
        found.append((m.start(), Period(s, e, f"Q{qn} {y}")))

    month_re = r"\b(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\b\.?(?:\s+(?:of\s+)?(20\d\d))?"
    for m in re.finditer(month_re, ql):
        name = m.group(1)
        if name == "may" and not m.group(2) and re.search(r"\bmay\s+(i|we|you|be|have)\b", ql[m.start():m.start() + 8]):
            continue
        mi = MONTHS[name]
        if m.group(2):
            y = int(m.group(2))
        else:  # latest year in the data that contains that month
            y = data_max.year if mi <= data_max.month else data_max.year - 1
        found.append((m.start(), month_period(y, mi)))

    for m in re.finditer(r"\b(?:in|for|during|of)?\s*(20\d\d)\b", ql):
        y = int(m.group(1))
        if any(abs(pos - m.start()) < 12 for pos, _ in found):
            continue
        found.append((m.start(), Period(date(y, 1, 1), min(date(y, 12, 31), data_max), str(y))))

    rel = [
        (r"\blast month\b", lambda: prev_period(month_period(data_max.year, data_max.month))
            if data_max.day < 28 else month_period(data_max.year, data_max.month)),
        (r"\bthis month\b", lambda: month_period(data_max.year, data_max.month)),
        (r"\blast week\b", lambda: Period(data_max - timedelta(days=6), data_max, "the last 7 days")),
        (r"\blast (\d+) days\b", None),
        (r"\blast year\b", lambda: Period(date(data_max.year - 1, 1, 1), date(data_max.year - 1, 12, 31),
                                         str(data_max.year - 1))),
        (r"\bthis year\b|\bytd\b|year to date", lambda: Period(date(data_max.year, 1, 1), data_max,
                                                               f"{data_max.year} to date")),
    ]
    for pat, fn in rel:
        for m in re.finditer(pat, ql):
            if fn is None:
                n = int(m.group(1))
                found.append((m.start(), Period(data_max - timedelta(days=n - 1), data_max, f"the last {n} days")))
            else:
                found.append((m.start(), fn()))

    found.sort(key=lambda x: x[0])
    out = []
    for _, p in found:
        p = Period(max(p.start, data_min), min(p.end, data_max), p.label)
        if p.start <= p.end and all((p.start, p.end) != (o.start, o.end) for o in out):
            out.append(p)
    return out


def detect(words: list[tuple[str, list[str]]], q: str, default=None):
    ql = q.lower()
    for key, ws in words:
        if any(w in ql for w in ws):
            return key
    return default


# Rule-based planner -------------------------------------------------------------------
def answer_rule_based(q: str, m: Metrics, default: Period, data_min: date, data_max: date, window: int) -> Answer:
    ql = q.lower()
    periods = parse_periods(q, data_min, data_max)
    metric = detect(METRIC_WORDS, q, "net_sales")
    dim = detect(DIM_WORDS, q)
    calls: list[str] = []

    def run(name, **kw):
        calls.append(fmt_call(name, **kw))
        return call(m, name, **kw)

    iso = lambda d: d.isoformat()  # noqa: E731

    # Anomalies --------------------------------------------------------------------------
    if re.search(r"unusual|anomal|outlier|weird|strange|spike|odd day|flag", ql):
        p = periods[0] if periods else default
        df = run("anomalies", start=iso(p.start), end=iso(p.end), window=window * 4 if window < 14 else window,
                 threshold=3.5)
        if df.empty:
            text = (f"No days in {p.label} were far from their usual level for that weekday "
                    f"(more than 3.5 robust standard deviations).")
        else:
            lows, highs = (df["Change %"] < 0).sum(), (df["Change %"] > 0).sum()
            worst = df.loc[df["Change %"].idxmin()] if lows else None
            text = f"I flagged **{len(df)} unusual day{'s' if len(df) != 1 else ''}** in {p.label}: {lows} low, {highs} high."
            if worst is not None:
                text += (f" The biggest drop was **{fmt_date(worst['Day'], '%a %b %-d, %Y')}** at ${worst['Net Sales']:,.0f}, "
                         f"{abs(worst['Change %']):.0f}% under its usual ${worst['Baseline']:,.0f} for a {worst['Weekday']}.")
        show = df.assign(Day=df["Day"].dt.strftime("%a %Y-%m-%d"))[["Day", "Net Sales", "Baseline", "Change %"]] \
            if not df.empty else df
        return Answer(text, calls, [("Unusual days", show)] if not df.empty else [],
                      range_note=f"{p.start} to {p.end}")

    # Refund reasons ---------------------------------------------------------------------
    if metric == "refunds" and re.search(r"why|reason", ql):
        p = periods[0] if periods else default
        df = run("refunds_by_reason", start=iso(p.start), end=iso(p.end))
        tot = run("metric_total", metric="refunds", start=iso(p.start), end=iso(p.end))["value"]
        if df.empty:
            return Answer(f"There were no refunds in {p.label}.", calls, range_note=f"{p.start} to {p.end}")
        top = df.iloc[0]
        text = (f"Refunds in {p.label} totalled **${tot:,.2f}** across {int(df['Count'].sum())} refunds. "
                f"The most common reason by value was **{top['Reason']}** (${top['Amount']:,.2f}, {int(top['Count'])} refunds).")
        return Answer(text, calls, [("Refunds by reason", df)], range_note=f"{p.start} to {p.end}")

    # Top items --------------------------------------------------------------------------
    if re.search(r"\b(top|best|most popular|best[- ]selling|sold the most|worst|least)\b", ql) and \
            (dim in (None, "item", "category") and re.search(r"item|product|sell|sold|seller|menu|drink|food", ql)):
        p = periods[0] if periods else default
        rank = "units" if re.search(r"units|quantity|how many|most popular|sold the most", ql) else "net_sales"
        n = int(re.search(r"\btop (\d+)", ql).group(1)) if re.search(r"\btop (\d+)", ql) else 10
        df = run("top_items", start=iso(p.start), end=iso(p.end), n=n, rank_by=rank)
        if df.empty:
            return Answer(f"No item data for {p.label}.", calls)
        t0 = df.iloc[0]
        text = (f"In {p.label}, the top item by {'units' if rank == 'units' else 'net sales'} was **{t0['Item']}** "
                f"({int(t0['Units']):,} units, ${t0['Net Sales']:,.0f}).")
        return Answer(text, calls, [(f"Top {n} items", df)], range_note=f"{p.start} to {p.end}")

    # Comparisons / why questions --------------------------------------------------------
    is_why = bool(re.search(r"\bwhy\b|slow|slower|down|drop|dip|decline|worse|bad|weak|up\b|grow|better|busier", ql))
    is_cmp = bool(re.search(r"\bvs\.?\b|versus|compare|compared|than|against", ql)) or len(periods) >= 2
    if (is_why or is_cmp) and periods:
        a = periods[0]
        b = periods[1] if len(periods) >= 2 else prev_period(a)
        # "Why was August slower than July": a=Aug, b=Jul
        by = dim or ("daypart" if metric != "units" else "category")
        res = run("compare_periods", metric=metric, a_start=iso(a.start), a_end=iso(a.end),
                  b_start=iso(b.start), b_end=iso(b.end), by=by)
        ch = res["change_pct"]
        direction = "up" if (ch or 0) >= 0 else "down"
        label = METRIC_LABEL[metric]
        text = (f"{a.label} {label} were **{format_metric(metric, res['a'])}**, {direction} "
                f"**{abs(ch or 0):.1f}%** on {b.label} ({format_metric(metric, res['b'])}).")
        asked_slow = bool(re.search(r"slow|down|drop|dip|decline|worse|weak|bad", ql))
        if asked_slow and (ch or 0) >= 0:
            text += " So the period was not slower overall."
        bars = None
        tables = []
        bd = res.get("breakdown")
        if bd is not None and not bd.empty:
            bd = bd[(bd["A"] != 0) | (bd["B"] != 0)]
            # ignore slivers (<2% of either period) so a $34 -> $0 evening doesn't headline the answer
            big = bd[(bd["A"].abs() >= 0.02 * bd["A"].abs().sum()) | (bd["B"].abs() >= 0.02 * bd["B"].abs().sum())]
            big = big if not big.empty else bd
            worst = big.loc[big["Change"].idxmin()]
            best = big.loc[big["Change"].idxmax()]
            name = str(worst[by])
            hours = f" ({DAYPART_HOURS[name]})" if by == "daypart" and name in DAYPART_HOURS else ""
            if worst["Change"] < 0:
                wp = f"down {abs(worst['Change %']):.1f}%, " if pd.notna(worst["Change %"]) else ""
                text += (f" By {by.replace('_', ' ')}, the part that fell most was **{name}{hours}**, "
                         f"{wp}{format_metric(metric, worst['B'])} → {format_metric(metric, worst['A'])}.")
            elif asked_slow:
                text += f" Every {by.replace('_', ' ')} was up."
            if best["Change"] > 0 and str(best[by]) != name:
                bp = f", up {best['Change %']:.1f}%" if pd.notna(best["Change %"]) else ""
                text += f" {best[by]} added the most ({format_metric(metric, best['Change'])}{bp})."
            if by in ("daypart", "weekday") or len(big) <= 8:
                bars = [(str(r[by]), float(r["Change %"]) if pd.notna(r["Change %"]) else 0.0) for _, r in big.iterrows()]
            tables.append((f"{label.capitalize()} by {by.replace('_', ' ')}",
                           bd.rename(columns={"A": a.label, "B": b.label})))
        if metric in ("net_sales", "units") and is_why:
            mv = run("item_movers", a_start=iso(a.start), a_end=iso(a.end), b_start=iso(b.start),
                     b_end=iso(b.end), n=6)
            if not mv.empty:
                drop = mv[mv["Change"] < 0].head(2)
                if not drop.empty:
                    text += " Biggest item declines: " + ", ".join(
                        f"{r['Item']} ({format_metric('net_sales', r['Change'])})" for _, r in drop.iterrows()) + "."
                tables.append(("Item movers", mv.rename(columns={"A": a.label, "B": b.label})))
        return Answer(text, calls, tables, bars, range_note=f"{a.label} ({a.start} to {a.end}) vs {b.label} ({b.start} to {b.end})")

    # Plain total, optionally broken down -------------------------------------------------
    p = periods[0] if periods else default
    tot = run("metric_total", metric=metric, start=iso(p.start), end=iso(p.end))["value"]
    text = f"{METRIC_LABEL[metric].capitalize()} for {p.label}: **{format_metric(metric, tot)}**."
    tables = []
    if dim:
        df = run("metric_by", metric=metric, start=iso(p.start), end=iso(p.end), by=dim)
        df = df[df[metric].fillna(0) != 0]
        if dim == "item":
            df = df.head(15)
        if not df.empty:
            top = df.loc[df[metric].idxmax()]
            k = top[dim]
            k = k.strftime("%b %Y") if isinstance(k, pd.Timestamp) else k
            text += f" Highest {dim.replace('_', ' ')}: **{k}** ({format_metric(metric, top[metric])})."
            if isinstance(df[dim].iloc[0], pd.Timestamp):
                df[dim] = df[dim].dt.strftime("%Y-%m-%d" if dim in ("day", "week") else "%b %Y")
            tables.append((f"{METRIC_LABEL[metric].capitalize()} by {dim.replace('_', ' ')}", df))
    return Answer(text, calls, tables, range_note=f"{p.start} to {p.end}")
