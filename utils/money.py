"""Parsing and formatting money."""

from __future__ import annotations

import pandas as pd


# The shape nearly every value in a US export has: optional minus, optional $, digits (thousands grouped by commas
# or not), optional decimals. Always has a digit; no spaces, parentheses or decimal commas.
_US = r"-?\$?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|-?\$?\.\d+"


def parse_money(series: pd.Series) -> pd.Series:
    """Convert strings like '$1,234.50', '-$3.00', '($3.00)', and European formats such as '1 234,50 $US',
    '1.234,50 €' or '−3,00' to floats (blank or junk -> 0.0). A comma followed by one or two final digits is a
    decimal comma; otherwise commas separate thousands.

    Plain US amounts (see _US) and blanks take a fast path (one match, two literal replaces, a cast); everything
    else goes through _parse_any, which handles every format. Both give the same number for a plain US amount."""
    if series.dtype.kind in "fi":
        return series.astype(float)
    s = series.astype(str)
    out = pd.Series(0.0, index=s.index, name=series.name)
    simple = s.str.fullmatch(_US).astype(bool)
    if simple.any():
        # (matched _US, so once $ and commas are gone every value is a plain number: a direct cast is safe)
        out[simple] = s[simple].str.replace("$", "", regex=False).str.replace(",", "", regex=False).astype(float)
    rest = ~simple & s.ne("")
    if rest.any():
        out[rest] = _parse_any(s[rest])
    return out


def _parse_any(series: pd.Series) -> pd.Series:
    """parse_money for any format (several passes over the text)."""
    s = series.str.strip()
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
