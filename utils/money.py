"""Parsing and formatting money."""

from __future__ import annotations

import pandas as pd


def parse_money(series: pd.Series) -> pd.Series:
    """Convert strings like '$1,234.50', '-$3.00', '($3.00)', and European formats such as '1 234,50 $US',
    '1.234,50 €' or '−3,00' to floats (blank or junk -> 0.0). A comma followed by one or two final digits is a
    decimal comma; otherwise commas separate thousands."""
    if series.dtype.kind in "fi":
        return series.astype(float)
    s = series.astype(str).str.strip()
    neg = (s.str.startswith("(") & s.str.endswith(")")) | s.str.startswith("-") | s.str.startswith("\u2212")
    s = s.str.replace(r"[^0-9.,]", "", regex=True)
    decimal_comma = s.str.contains(r",\d{1,2}$", regex=True)
    s = s.where(~decimal_comma, s.str.replace(".", "", regex=False).str.replace(",", ".", regex=False))
    s = s.str.replace(",", "", regex=False)
    out = pd.to_numeric(s, errors="coerce").fillna(0.0)
    return out.where(~neg, -out)


def format_money(x: float | None, decimals: int = 0) -> str:
    """1234.5 -> '$1,235'; -3 -> '-$3'; None -> '–'."""
    if x is None:
        return "–"
    sign = "-" if x < 0 else ""
    return f"{sign}${abs(x):,.{decimals}f}"


def pct_change(a: float | None, b: float | None) -> float | None:
    """Percent change from b to a, or None when there is no base to compare with."""
    if b is None or b == 0 or a is None:
        return None
    return (a - b) / abs(b) * 100
