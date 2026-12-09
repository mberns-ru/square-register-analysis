"""Date ranges, named periods and export-file periods."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

# Square export filenames carry their period, e.g. transactions-2026-08-01-2026-09-01.csv
PERIOD_RE = re.compile(r"(\d{4}-\d{2}-\d{2}-\d{4}-\d{2}-\d{2})")


@dataclass
class Period:
    start: date
    end: date
    label: str


def file_period(filename: str) -> str:
    """The export period in a Square filename, or the filename itself if it has none."""
    m = PERIOD_RE.search(filename)
    return m.group(1) if m else filename


def filter_range(df: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    """Rows whose 'Day' column (or DatetimeIndex) falls in [start, end]."""
    if df.empty:
        return df
    col = df["Day"] if "Day" in df.columns else df.index
    m = (col >= pd.Timestamp(start)) & (col <= pd.Timestamp(end))
    return df[m]


def prior_range(start: date, end: date) -> tuple[date, date]:
    """The equally long range that ends the day before start."""
    span = (pd.Timestamp(end) - pd.Timestamp(start)).days + 1
    pe = pd.Timestamp(start) - pd.Timedelta(days=1)
    ps = pe - pd.Timedelta(days=span - 1)
    return ps.date(), pe.date()


def fmt_date(d, spec: str) -> str:
    """strftime that understands %-d (day without a leading zero) on every OS; Windows rejects it."""
    return d.strftime(spec.replace("%-d", str(d.day)))


def range_label(start: date, end: date) -> str:
    """'Jun 3, 2026 – Aug 31, 2026'."""
    return f"{fmt_date(start, '%b %-d, %Y')} – {fmt_date(end, '%b %-d, %Y')}"


def month_period(y: int, m: int) -> Period:
    last = calendar.monthrange(y, m)[1]
    return Period(date(y, m, 1), date(y, m, last), f"{calendar.month_name[m]} {y}")


def prev_period(p: Period) -> Period:
    """The period just before p: the previous month(s) for whole months, otherwise the same number of days."""
    if p.start.day == 1 and (p.end + timedelta(days=1)).day == 1:  # whole month(s)
        pe = p.start - timedelta(days=1)
        months = (p.end.year - p.start.year) * 12 + p.end.month - p.start.month + 1
        y, m = pe.year, pe.month - months + 1
        while m <= 0:
            m += 12
            y -= 1
        ps = date(y, m, 1)
        if months == 1:
            return month_period(ps.year, ps.month)
        return Period(ps, pe, f"{ps:%b %Y}–{pe:%b %Y}")
    span = (p.end - p.start).days + 1
    pe = p.start - timedelta(days=1)
    ps = pe - timedelta(days=span - 1)
    return Period(ps, pe, f"{fmt_date(ps, '%b %-d')}–{fmt_date(pe, '%b %-d, %Y')}")
