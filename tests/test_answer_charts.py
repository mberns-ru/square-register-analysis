"""Charts drawn for AI Analyst answers pick sensible axes for each kind of table."""

from __future__ import annotations

import pandas as pd

from frontend import answer_charts as ac


def kinds(fig):
    return [(tr.type, getattr(tr, "orientation", None) or "v", tr.name) for tr in fig.data]


def test_months_are_a_line_in_dollars():
    fig = ac.figure_for([("Net sales by month", pd.DataFrame({"month": ["Jan 2026", "Feb 2026", "Mar 2026"],
                                                              "net_sales": [1.0, 2.0, 3.0]}))])
    assert kinds(fig) == [("scatter", "v", "Net sales")] and fig.layout.yaxis.tickprefix == "$"


def test_items_are_horizontal_bars_ranked_top_down():
    df = pd.DataFrame({"Item": [f"Item number {i}" for i in range(10)], "Category": ["Coffee"] * 10,
                       "Units": range(10), "Net Sales": [float(i) for i in range(10)]})
    fig = ac.figure_for([("Top items", df)])
    assert kinds(fig)[0][:2] == ("bar", "h") and fig.layout.yaxis.autorange == "reversed"
    assert list(fig.data[0].x) == list(df["Net Sales"])  # net sales preferred over units


def test_comparison_shows_both_periods_and_skips_change_columns():
    df = pd.DataFrame({"Item": ["Latte", "Mocha"], "August 2026": [5.0, 4.0], "July 2026": [3.0, 6.0],
                       "Change": [2.0, -2.0]})
    assert [k[2] for k in kinds(ac.figure_for([("Movers", df)]))] == ["August 2026", "July 2026"]


def test_unusual_days_stay_upright_with_their_normal_level():
    df = pd.DataFrame({"Day": ["Sat 2026-08-22", "Tue 2026-08-25"], "Net Sales": [602.0, 118.0],
                       "Baseline": [300.0, 290.0], "Change %": [100.0, -60.0]})
    assert kinds(ac.figure_for([("Unusual days", df)])) == [("bar", "v", "Net Sales"), ("scatter", "v", "Normal level")]


def test_counts_are_not_dollars_and_single_values_have_no_chart():
    fig = ac.figure_for([("Units by category", pd.DataFrame({"category": ["Coffee", "Tea"], "units": [5, 3]}))])
    assert not fig.layout.yaxis.tickprefix
    assert ac.figure_for([("Total", pd.DataFrame({"metric": ["net sales"], "value": [5.0]}))]) is None
    assert ac.figure_for([]) is None
