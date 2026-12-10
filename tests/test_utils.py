"""Unit tests for utils/ (pure helpers: no app, database or Streamlit imports)."""

from __future__ import annotations

import ast
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from utils import colors, constants, dates, export, formatting, money, security, timeparts

UTILS = Path(__file__).resolve().parents[1] / "utils"


def test_utils_import_nothing_from_the_app():
    """utils/ sits below every layer: it may not import services, models, endpoints, frontend or streamlit."""
    banned = {"services", "models", "endpoints", "frontend", "streamlit", "main", "config"}
    for f in UTILS.glob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for n in names:
                assert n.split(".")[0] not in banned, f"{f.name} imports {n}"


# money -------------------------------------------------------------------------------------
def test_parse_money_formats():
    s = pd.Series(["$1,234.50", "-$3.00", "($3.00)", "$0.00", "", "abc", "12"])
    assert money.parse_money(s).tolist() == [1234.5, -3.0, -3.0, 0.0, 0.0, 0.0, 12.0]


def test_parse_money_fast_path_matches_the_full_parser():
    """Plain US amounts take a fast path; it must give what the any-format parser gives, and anything that only
    looks plain (decimal commas, spaces, a minus after the $) must still be read the slow, careful way."""
    import random
    random.seed(7)
    chars = list("0123456789$,.- ()\u2212€")
    odd = ["1,50", "1,500", "$1,23", " $4.00 ", "$-3.00", "1 234,50 $US", "1.234,50 €", "\u22123,00", "$", "-",
           "$.50", "1e5", "12,345,6", "1,234,567.891"]
    rnd = ["".join(random.choice(chars) for _ in range(random.randint(0, 9))) for _ in range(20000)]
    us = [f"{random.choice(['', '-'])}${random.uniform(0, 1e6):,.2f}" for _ in range(20000)]
    s = pd.Series(odd + rnd + us, dtype=str)
    assert money.parse_money(s).tolist() == money._parse_any(s).tolist()


def test_parse_money_passes_numbers_through():
    assert money.parse_money(pd.Series([1, 2])).tolist() == [1.0, 2.0]


@pytest.mark.parametrize("x, d, out", [(1234.5, 0, "$1,234"), (1234.5, 2, "$1,234.50"), (-3, 0, "-$3"),
                                       (0, 2, "$0.00"), (None, 0, "–")])
def test_format_money(x, d, out):
    assert money.format_money(x, d) == out


def test_pct_change():
    assert money.pct_change(110, 100) == pytest.approx(10.0)
    assert money.pct_change(90, -100) == pytest.approx(190.0)  # relative to |base|
    assert money.pct_change(5, 0) is None and money.pct_change(None, 5) is None and money.pct_change(5, None) is None


# timeparts ---------------------------------------------------------------------------------
def test_daypart_edges():
    hours = pd.Series([0, 10, 11, 12, 13, 16, 17, 23, np.nan])
    assert timeparts.daypart(hours).tolist()[:8] == ["Morning", "Morning", "Midday", "Midday", "Afternoon",
                                                     "Afternoon", "Evening", "Evening"]
    assert pd.isna(timeparts.daypart(hours).iloc[8])


def test_parse_hour():
    out = timeparts.parse_hour(pd.Series(["08:14:33", "23:59:59", "bad"]))
    assert out.iloc[:2].tolist() == [8, 23] and pd.isna(out.iloc[2])


# dates -------------------------------------------------------------------------------------
def test_file_period():
    assert dates.file_period("transactions-2025-03-01-2025-04-01 (1).csv") == "2025-03-01-2025-04-01"
    assert dates.file_period("items-2025-03-01-2025-04-01.csv") == "2025-03-01-2025-04-01"
    assert dates.file_period("export.csv") == "export.csv"


def test_filter_range_column_and_index():
    df = pd.DataFrame({"Day": pd.to_datetime(["2026-01-01", "2026-01-15", "2026-02-01"]), "v": [1, 2, 3]})
    assert dates.filter_range(df, date(2026, 1, 1), date(2026, 1, 31))["v"].tolist() == [1, 2]
    idx = df.set_index("Day")
    assert dates.filter_range(idx, date(2026, 1, 15), date(2026, 2, 1))["v"].tolist() == [2, 3]
    assert dates.filter_range(pd.DataFrame(), date(2026, 1, 1), date(2026, 1, 2)).empty


def test_prior_range_and_label():
    assert dates.prior_range(date(2026, 3, 1), date(2026, 3, 31)) == (date(2026, 1, 29), date(2026, 2, 28))
    assert dates.prior_range(date(2026, 1, 1), date(2026, 1, 1)) == (date(2025, 12, 31), date(2025, 12, 31))
    assert dates.range_label(date(2026, 6, 3), date(2026, 8, 31)) == "Jun 3, 2026 – Aug 31, 2026"


def test_month_and_prev_period():
    assert dates.month_period(2024, 2) == dates.Period(date(2024, 2, 1), date(2024, 2, 29), "February 2024")
    assert dates.prev_period(dates.month_period(2026, 1)) == dates.month_period(2025, 12)
    q = dates.Period(date(2026, 4, 1), date(2026, 6, 30), "Q2 2026")
    assert dates.prev_period(q) == dates.Period(date(2026, 1, 1), date(2026, 3, 31), "Jan 2026–Mar 2026")
    days = dates.Period(date(2026, 3, 10), date(2026, 3, 16), "a week")
    assert dates.prev_period(days) == dates.Period(date(2026, 3, 3), date(2026, 3, 9), "Mar 3–Mar 9, 2026")


# formatting --------------------------------------------------------------------------------
@pytest.mark.parametrize("metric, v, out", [("net_sales", 1234.4, "$1,234"), ("avg_ticket", 7.456, "$7.46"),
                                            ("refunds", -50, "-$50"), ("transactions", 1234.0, "1,234"),
                                            ("units", None, "–")])
def test_format_metric(metric, v, out):
    assert formatting.format_metric(metric, v) == out


def test_esc():
    assert formatting.esc('<b>"Tom & Jerry"</b>') == "&lt;b&gt;&quot;Tom &amp; Jerry&quot;&lt;/b&gt;"


def test_constants_are_consistent():
    assert constants.MONEY_METRICS <= set(constants.METRICS)
    assert set(constants.METRIC_LABEL) == set(constants.METRICS)
    assert len(constants.DAYPART_BINS) == len(constants.DAYPARTS) + 1
    assert set(constants.DAYPART_HOURS) == set(constants.DAYPARTS)


# colors ------------------------------------------------------------------------------------
def test_colors():
    assert colors.hex_to_rgb("#5B5BD6") == (91, 91, 214)
    assert colors.rgb_to_hex((91, 91, 214)) == "#5B5BD6"
    assert colors.rgb_to_hex((-5, 300, 12.6)) == "#00FF0D"  # clamped and rounded
    assert colors.mix("#000000", "#FFFFFF", 0.5) == "#808080"
    assert colors.mix("#5B5BD6", "#FFFFFF", 0) == "#5B5BD6"
    assert colors.rgba("#FF0000", 0.5) == "rgba(255,0,0,0.5)"
    assert colors.luminance("#FFFFFF") == pytest.approx(1.0) and colors.luminance("#000000") == 0.0


# export ------------------------------------------------------------------------------------
def test_to_csv_bytes():
    df = pd.DataFrame({"a": [1, 2]}, index=["x", "y"])
    assert export.to_csv_bytes(df) == b"a\n1\n2\n"
    assert export.to_csv_bytes(df, index=True) == b",a\nx,1\ny,2\n"


# security ----------------------------------------------------------------------------------------
def test_email_and_password_rules():
    assert security.normalize_email("  Robin@Example.COM ") == "robin@example.com"
    assert security.normalize_email("robin@example") is None and security.normalize_email(None) is None
    assert security.password_problem("short") == "Password must be at least 8 characters."
    assert security.password_problem("long-enough", "different") == "Passwords don't match."
    assert security.password_problem("long-enough", "long-enough") is None



def test_permission_rules():
    assert security.role_preset("owner") == sorted(security.PERMISSIONS)
    assert security.role_preset("manager") == ["edit_expenses", "use_analyst", "view_pnl"]
    assert security.role_preset("viewer") == ["use_analyst", "view_pnl"]
    viewer = {"role": "viewer", "permissions": ["use_analyst"]}
    assert security.allowed(viewer, "upload") and security.allowed(viewer, "use_analyst")
    assert not security.allowed(viewer, "view_pnl") and not security.allowed(viewer, "edit_expenses")
    assert security.allowed({"role": "owner", "permissions": []}, "manage_team")  # owners always
    assert not security.allowed({"role": "admin", "permissions": ["view_pnl"]}, "upload")  # admin view: read-only
    assert security.allowed({"role": "manager"}, "edit_expenses")  # no permissions sent: the role's preset
    assert not security.allowed(None, "upload")
    assert security.clean_permissions(["view_pnl", "edit_expenses", "view_pnl"]) == ["edit_expenses", "view_pnl"]
    with pytest.raises(ValueError, match="Unknown permission: fly"):
        security.clean_permissions(["fly"])
    pw = security.temporary_password()
    assert len(pw) == 14 and pw.isalnum() and any(c.isdigit() for c in pw) and pw != security.temporary_password()
