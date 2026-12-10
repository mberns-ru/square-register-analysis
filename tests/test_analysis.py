"""The analyst's multi-step analysis tools (services/analysis.py) and the data description it is prompted with."""

from __future__ import annotations

import re

import numpy as np
import pandas as pd
import pytest

from services import analysis
from services.metrics import call

S, E = "2026-03-01", "2026-08-31"


def test_correlations_match_pandas_and_rank_by_strength(metrics):
    out = call(metrics, "correlations", start=S, end=E, series=["net_sales", "transactions", "weekend"])
    assert len(out) == 3 and out["pearson_r"].abs().is_monotonic_decreasing
    days = analysis._trading_days(metrics, S, E)
    ns = metrics.metric_by("net_sales", S, E, "day").set_index("day")["net_sales"].reindex(days)
    tr = metrics.metric_by("transactions", S, E, "day").set_index("day")["transactions"].reindex(days)
    row = out[(out["x"] == "net_sales") & (out["y"] == "transactions")].iloc[0]
    assert row["pearson_r"] == round(ns.corr(tr), 3) and row["periods"] == len(days)
    assert row["strength"].endswith("positive")


def test_correlations_reject_unknown_series_and_too_few(metrics):
    with pytest.raises(ValueError, match="unknown series"):
        call(metrics, "correlations", start=S, end=E, series=["net_sales", "weather"])
    with pytest.raises(ValueError, match="between 2 and 8"):
        call(metrics, "correlations", start=S, end=E, series=["net_sales"])
    with pytest.raises(ValueError, match="no item called"):
        call(metrics, "correlations", start=S, end=E, series=["net_sales", "item:Unicorn Latte"])


def test_sales_drivers_explain_weekday_pattern(metrics):
    out = call(metrics, "sales_drivers", metric="net_sales", start=S, end=E)
    eff = out["effects"].set_index("factor")["effect"]
    assert 0 < out["r_squared"] <= 1 and out["trading_days"] > 150
    assert out["strongest_weekday"] == eff[["Tuesday", "Wednesday", "Thursday", "Friday", "Saturday",
                                            "Sunday"]].idxmax()
    assert "July vs March" in eff.index


def test_metric_cross_totals_add_up_to_metric_by(metrics):
    t = call(metrics, "metric_cross", metric="net_sales", start=S, end=E, rows="weekday", columns="daypart")
    by_weekday = metrics.metric_by("net_sales", S, E, "weekday").set_index("weekday")["net_sales"]
    assert np.allclose(t.set_index("weekday").sum(axis=1).to_numpy(), by_weekday.round(2).to_numpy(), atol=0.05)


def test_metric_cross_average_per_day_divides_by_matching_days(metrics):
    tot = call(metrics, "metric_cross", metric="transactions", start=S, end=E, rows="weekday", columns="hour")
    avg = call(metrics, "metric_cross", metric="transactions", start=S, end=E, rows="weekday", columns="hour",
               value="average_per_day")
    days = analysis._trading_days(metrics, S, E)
    saturdays = int((days.day_of_week == 5).sum())
    sat_tot, sat_avg = (f.set_index("weekday").loc["Saturday"] for f in (tot, avg))
    assert np.allclose(sat_avg.to_numpy(), (sat_tot / saturdays).round(2).to_numpy(), atol=0.01)


def test_metric_cross_share_of_row_sums_to_100(metrics):
    t = call(metrics, "metric_cross", metric="net_sales", start=S, end=E, rows="category", columns="daypart",
             value="share_of_row")
    assert np.allclose(t.set_index("category").sum(axis=1), 100, atol=0.3)


def test_menu_engineering_classes(metrics):
    out = call(metrics, "menu_engineering", start=S, end=E)
    t = out["table"]
    assert set(t["Class"]) <= {"Star", "Plowhorse", "Puzzle", "Dog"} and sum(out["counts"].values()) == out["items"]
    for _, r in t.iterrows():
        popular, pricey = r["Mix %"] >= out["popularity_cutoff_mix_pct"], r["Avg Price"] >= out["price_cutoff"]
        assert r["Class"] == {(True, True): "Star", (True, False): "Plowhorse", (False, True): "Puzzle",
                              (False, False): "Dog"}[(popular, pricey)]


def test_basket_pairs_counts_shared_transactions(metrics):
    out = call(metrics, "basket_pairs", start=S, end=E, n=3, min_count=1, rank_by="count")
    top = out["pairs"].iloc[0]
    it = metrics._items(S, E)
    it = it[it["Event Type"].eq("Payment") & (it["Qty"] > 0)]
    a = set(it.loc[it["Item"].eq(top["Item A"]), "Transaction ID"])
    b = set(it.loc[it["Item"].eq(top["Item B"]), "Transaction ID"])
    assert top["Together"] == len(a & b)
    only = call(metrics, "basket_pairs", start=S, end=E, item="Latte", min_count=1)["pairs"]
    assert ((only["Item A"] == "Latte") | (only["Item B"] == "Latte")).all()


def test_price_scenario_follows_elasticity(metrics):
    out = call(metrics, "price_scenario", item="Latte", start=S, end=E, price_change_pct=10, elasticity=-0.5)
    sc = out["scenarios"].set_index("elasticity")
    if out["elasticity_source"] == "assumed":
        assert out["elasticity_used"] == -0.5
    assert sc.loc[-1.0, "change_in_net_sales"] == pytest.approx(0, abs=0.02)  # unit elasticity: revenue unchanged
    assert sc.loc[-0.5, "change_in_net_sales"] > 0 > sc.loc[-1.5, "change_in_net_sales"]


def test_describe_has_names_but_no_money(metrics):
    text = analysis.describe(metrics)
    assert "Latte" in text and "Coffee" in text and "trading days" in text
    assert not re.search(r"\$|\d+\.\d\d\b", text)  # counts and dates only, no sales figures


def test_describe_without_data():
    from services.metrics import Metrics
    assert "no transactions" in analysis.describe(Metrics(pd.DataFrame(), pd.DataFrame()))


def test_tables_inside_dict_results_are_shown(monkeypatch, metrics):
    from services.analyst import service
    from services.analyst.llm.base import ToolCall
    from tests.conftest import DATA_MAX, LAST_90
    from utils.dates import Period

    class Scripted:
        label, model = "Fake", "fake"

        def __init__(self):
            self.turn, self.system = 0, ""

        def chat(self, system, msgs, tools, max_tokens):
            self.system, self.turn = system, self.turn + 1
            if self.turn == 1:
                return type("R", (), {"wants_tools": True, "parts": [], "tool_calls": [
                    ToolCall("t1", "menu_engineering", {"start": S, "end": E})]})()
            return type("R", (), {"wants_tools": False, "text": "Done."})()

    p = Scripted()
    a = service.answer_with_llm(p, "Which items should I promote?", metrics, Period(*LAST_90, "x"),
                                pd.Timestamp("2024-09-01").date(), DATA_MAX, [])
    assert [t for t, _ in a.tables] == ["Menu engineering"] and "Items by category" in p.system
