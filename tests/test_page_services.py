"""Unit tests for the page services and services/ml (added in Step 4)."""

from __future__ import annotations

import ast
import json
import sys
import types
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from services import expenses, forecast, items, refunds, reports
from services.ml import registry
from services.ml.base import Forecaster, backtest
from services.ml.seasonal_blend import SeasonalBlend
from tests.conftest import LAST_90
from utils.export import to_csv_bytes

ROOT = Path(__file__).resolve().parents[1]


def test_services_never_import_the_frontend():
    for f in (ROOT / "services").rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for m in mods:
                assert m.split(".")[0] not in {"frontend", "streamlit", "endpoints"}, f"{f.name} imports {m}"


# ML ---------------------------------------------------------------------------------------------
def test_registry():
    assert registry.get_forecaster().name == "seasonal_blend"
    assert registry.get_detector().name == "robust_zscore"  # the default since Step 11
    assert set(registry.available()) == {"forecasters", "detectors"}
    with pytest.raises(ValueError, match="Unknown forecaster"):
        registry.get_forecaster("prophet")


def test_forecast_uses_no_data_after_origin(dataset):
    s = dataset["daily"]["Net Sales"]
    origin = pd.Timestamp("2026-05-31")
    future_scrambled = s.copy()
    future_scrambled[future_scrambled.index > origin] = 99999.0
    m = SeasonalBlend()
    pd.testing.assert_series_equal(m.forecast(s, origin, 30), m.forecast(future_scrambled, origin, 30))


def test_short_history_falls_back_to_weekday_model():
    idx = pd.date_range("2026-01-01", periods=60)
    s = pd.Series(np.where(idx.day_of_week == 5, 200.0, 100.0), index=idx)  # Saturdays double
    f = SeasonalBlend().forecast(s, idx[-1], 14)
    assert len(f) == 14 and f.index[0] == idx[-1] + pd.Timedelta(days=1)
    assert (f[f.index.day_of_week == 5] == 200).all() and (f[f.index.day_of_week != 5] == 100).all()
    assert np.isnan(backtest(SeasonalBlend(), s, 14).mape)  # under 90 days of history: no backtest


def test_any_forecaster_plugs_into_backtest():
    class Flat(Forecaster):
        name = "flat"

        def forecast(self, s, origin, horizon):
            return pd.Series(s[s.index <= origin].mean(), index=pd.date_range(origin + pd.Timedelta(days=1),
                                                                              periods=horizon))
    s = pd.Series(100.0, index=pd.date_range("2025-01-01", periods=200))
    bt = backtest(Flat(), s, 14)
    assert bt.mape == 0 and len(bt.errors) == 14 * 4


def test_detector_finds_an_injected_spike():
    idx = pd.date_range("2026-01-01", periods=120)
    rng = np.random.default_rng(0)
    s = pd.Series(300 + rng.normal(0, 10, len(idx)), index=idx)
    s[pd.Timestamp("2026-04-15")] = 900
    out = registry.get_detector().detect(s, "2026-03-01", "2026-04-30", window=28, threshold=3)
    spike = out.set_index("Day").loc[pd.Timestamp("2026-04-15")]
    assert spike["Change %"] > 150 and spike["Change %"] == out["Change %"].max()
    # Known limitation: with window=28 each baseline uses only 4 same-weekday points, so pure noise can also
    # cross the threshold (4 extra days here). Kept as-is in Step 4; revisit when adding detectors.
    assert len(out) <= 6


def test_sales_forecast_band(dataset):
    fc = forecast.sales_forecast(dataset["daily"], 30)
    assert len(fc.sales) == 30 and (fc.low <= fc.sales).all() and (fc.sales <= fc.high).all() and (fc.low >= 0).all()
    assert fc.origin == dataset["daily"].index.max() and 0 < fc.mape < 100
    assert fc.last_year.index.equals(fc.sales.index) and len(fc.transactions) == 30


def test_forecast_from_an_earlier_day_with_a_training_window(dataset):
    daily = dataset["daily"]
    start = daily.index.max() - pd.Timedelta(days=20)
    fc = forecast.sales_forecast(daily, 30, "seasonal_blend", origin=start, train_days=182)
    assert fc.origin == start and fc.train_start == start - pd.Timedelta(days=181)
    assert fc.sales.index[0] == start + pd.Timedelta(days=1) and len(fc.sales) == 30
    # the first 20 days already sold are returned for comparison, the rest aren't known yet
    assert fc.actual.iloc[:20].notna().all() and fc.actual.iloc[20:].isna().all()
    known = fc.actual.iloc[:20]
    assert fc.actual_mape == pytest.approx(((fc.sales.iloc[:20] - known).abs() / known)[known > 0].mean() * 100)
    # the model only ever sees the window: changing data before it doesn't change the forecast
    older = daily.copy()
    older.loc[older.index < fc.train_start, "Net Sales"] *= 3
    again = forecast.sales_forecast(older, 30, "seasonal_blend", origin=start, train_days=182)
    pd.testing.assert_series_equal(fc.sales, again.sales)


def test_forecast_band_comes_from_tests_after_a_year_of_history(dataset):
    daily = dataset["daily"]
    fc = forecast.sales_forecast(daily, 30, "seasonal_blend")
    bt = forecast.walk_forward("seasonal_blend", daily["Net Sales"], 28, windows=4)
    assert fc.train_start == daily.index.min() and fc.mape == pytest.approx(bt.mape)  # learns from all history
    assert fc.actual.isna().all() and np.isnan(fc.actual_mape)  # nothing has sold yet after the last day
    short = forecast.sales_forecast(daily.iloc[-300:], 30, "seasonal_blend")  # under a year: nothing to test yet
    assert np.isnan(short.mape) and (short.high > short.sales).all()  # a default band instead


def test_recent_check_compares_with_what_sold(dataset):
    daily = dataset["daily"]
    chk = forecast.recent_check(daily, 30, "seasonal_blend", None)
    assert chk.origin == daily.index.max() - pd.Timedelta(days=30) and chk.sales.index[-1] == daily.index.max()
    assert chk.actual.notna().all() and chk.actual_mape > 0
    assert forecast.recent_check(daily.iloc[-60:], 30, "seasonal_blend", None) is None  # too little history


def test_staffing_and_prep(dataset):
    origin = dataset["daily"].index.max()
    grid = forecast.staffing_grid(dataset["tx"], dataset["daily"]["Transactions"], origin)
    assert list(grid.index)[0] == "Monday" and list(grid.columns) == ["Morning", "Midday", "Afternoon", "Evening"]
    prep = forecast.prep_list(dataset["items"], origin, n=3)
    assert len(prep) == 3 and all(units > 0 for _, units in prep)


# Items / refunds / reports -----------------------------------------------------------------------
def test_cost_table_keeps_edits_and_adds_new_categories():
    t = items.cost_table(["Bakery", "Coffee"])
    assert t["Cost %"].tolist() == [30.0, 30.0]
    t.loc[t["Category"] == "Coffee", "Cost %"] = 22.0
    t2 = items.cost_table(["Bakery", "Coffee", "Tea"], t)
    assert dict(zip(t2["Category"], t2["Cost %"])) == {"Bakery": 30.0, "Coffee": 22.0, "Tea": 30.0}


def test_item_table_margins_follow_cost(dataset):
    it = dataset["items"]
    cats = sorted(items.with_category_labels(it)["Category"].unique())
    cheap = items.item_table(it, items.cost_table(cats).assign(**{"Cost %": 10.0}))
    dear = items.item_table(it, items.cost_table(cats).assign(**{"Cost %": 50.0}))
    assert (cheap["Est. margin"] > dear["Est. margin"]).all()
    assert cheap["Est. margin"].sum() == pytest.approx(cheap["Net"].sum() * 0.9)
    assert "(none)" in set(cheap["Category"])  # the uncategorised fixture item


def test_refund_summary_is_consistent(dataset):
    sm = refunds.summary(dataset["tx"], dataset["tx"], date(2024, 9, 1), date(2026, 8, 31))
    assert sm.count == len(sm.refunds) == len(sm.linked) and sm.amount == pytest.approx(sm.refunds["Amount"].sum())
    assert sm.match_rate == 1.0  # every fixture refund points at a real payment
    assert (sm.linked["Days to refund"].between(0, 3)).all()
    assert refunds.by_reason(sm.refunds)["Count"].sum() == sm.count


def test_month_report_needs_theme_colors(dataset):
    with pytest.raises(KeyError):
        reports.month_report_html(dataset["tx"], dataset["items"], pd.Period("2026-07", "M"),
                                  reports.full_month_pl(dataset["daily"], expenses.empty_book()), {})


def test_quality_rows(dataset):
    rows = dict(reports.quality_rows(dataset["tx_report"]))
    assert rows["Rows with bad dates (rejected)"] == 1 and rows["Duplicate files skipped"] == 1


# Expenses ---------------------------------------------------------------------------------------
def test_draft_lines_and_posting():
    lines = expenses.draft_lines([{"Item": "Milk", "Qty": "6", "Unit price": 4.5, "Category": "Ingredients"},
                                  {"Item": "Lids", "Qty": None, "Unit price": None, "Category": "Supplies"}])
    assert lines["Qty"].tolist() == [6.0, 1.0] and pd.isna(lines.loc[1, "Unit price"])
    when = date(2026, 8, 1)
    confirmed = expenses.post_draft(lines, "Costco", when, "Confirmed", gap=None, estimated=False)
    assert [(r["Description"], r["Amount"], r["Status"]) for r in confirmed] == [("Milk ×6 @ $4.50", 27.0, "Confirmed")]
    anyway = expenses.post_draft(lines, "Costco", when, "Confirmed", gap=8.0, estimated=True)
    assert [(r["Amount"], r["Status"]) for r in anyway] == [(27.0, "Estimated"), (8.0, "Estimated")]
    assert expenses.draft_lines([])["Source"].tolist() == ["manual"]


def test_book_csv_round_trip():
    book = expenses.sample_book(date(2025, 1, 1))
    back = expenses.book_from_csv(pd.read_csv(pd.io.common.BytesIO(to_csv_bytes(book))))
    assert list(back.columns) == expenses.COLUMNS and back["Amount"].tolist() == book["Amount"].tolist()
    assert back["Start Date"].tolist() == [date(2025, 1, 1)] * len(book)
    old_format = pd.DataFrame([{"Category": "Rent", "Description": "Lease", "Amount": 10.0, "Frequency": "Monthly",
                                "Start Date": "2025-01-01", "End Date": None}])
    assert expenses.book_from_csv(old_format).loc[0, "Status"] == "Estimated"


def test_period_allocation():
    book = expenses.sample_book(date(2025, 1, 1))
    alloc, total = expenses.period_allocation(book, *LAST_90)
    assert total == pytest.approx(alloc.values.sum()) and total > 0
    assert expenses.period_allocation(expenses.empty_book(), *LAST_90)[1] == 0.0


def test_read_purchases_request_and_parsing(monkeypatch):
    """No network: a fake `anthropic` module records the request and returns a canned structured reply."""
    sent = {}

    class Messages:
        def create(self, **kw):
            sent.update(kw)
            reply = {"purchases": [
                {"vendor": "Costco", "date": "2026-08-01", "stated_total": 30,
                 "lines": [{"item": "Milk", "qty": 6, "unit_price": 4.5, "category": "Ingredients"},
                           {"item": "Lids", "qty": 1, "unit_price": None, "category": "Supplies"}]},
                {"vendor": "Target", "date": None, "stated_total": None,
                 "lines": [{"item": "Soap", "qty": 0, "unit_price": 3, "category": "Made up"}]}]}
            return types.SimpleNamespace(stop_reason="end_turn",
                                         content=[types.SimpleNamespace(type="text", text=json.dumps(reply))])

    fake = types.SimpleNamespace(Anthropic=lambda api_key: types.SimpleNamespace(messages=Messages(), key=api_key))
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    found = expenses.read_purchases("6 milk", b"%PDF-1.4", "application/pdf", "sk-test", model="m-1",
                                    today=date(2026, 8, 5))
    assert sent["model"] == "m-1" and sent["messages"][0]["content"][0]["type"] == "document"
    assert sent["output_config"]["format"]["schema"] == expenses.PURCHASES_SCHEMA and "2026-08-05" in sent["system"]
    assert [p["vendor"] for p in found] == ["Costco", "Target"]
    assert [ln["Source"] for ln in found[0]["lines"]] == ["receipt", "receipt"]
    assert found[1]["lines"][0] == {"Item": "Soap", "Qty": 1, "Unit price": 3, "Category": "Other", "Source": "receipt"}
    out = expenses.extract_with_claude("6 milk", None, None, "sk-test")
    assert out["vendor"] == "Costco" and [ln["Source"] for ln in out["lines"]] == ["stated", "needs price"]


def test_big_photos_are_shrunk_to_fit():
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.effect_noise((3000, 4000), 80).convert("RGB").save(buf, "PNG")  # noise doesn't compress: a big file
    assert buf.tell() > expenses.MAX_IMAGE_BYTES
    data, kind = expenses.fit_image(buf.getvalue(), "image/png")
    assert kind == "image/jpeg" and len(data) <= expenses.MAX_IMAGE_BYTES
    assert max(Image.open(io.BytesIO(data)).size) <= expenses.MAX_EDGE
    small = b"\x89PNG small"
    assert expenses.fit_image(small, "image/png") == (small, "image/png")


def test_discounts_and_unpriced_items_when_booking():
    lines = expenses.draft_lines([{"Item": "Cups", "Qty": 1, "Unit price": 54.5, "Category": "Supplies"},
                                  {"Item": "Member discount", "Qty": 1, "Unit price": -3, "Category": "Other"},
                                  {"Item": "Towels", "Qty": 1, "Unit price": None, "Category": "Supplies"}])
    rows = expenses.post_draft(lines, "Depot", date(2026, 8, 1), "Confirmed", gap=10.0, estimated=True)
    assert [(r["Description"], r["Amount"], r["Category"]) for r in rows] == [
        ("Cups ×1 @ $54.50, less $3.00 member discount", 51.5, "Supplies"),
        ("Towels (not itemized)", 10.0, "Supplies")]


def test_smoothed_forecast_keeps_totals_and_narrows_the_band(dataset):
    fc = forecast.sales_forecast(dataset["daily"], 60, "seasonal_blend")
    inner = slice(3, -3)  # away from the ends, every point averages a full week
    assert fc.smooth_sales.iloc[inner].sum() == pytest.approx(fc.sales.iloc[inner].sum(), rel=0.02)
    assert fc.smooth_sales.diff().abs().mean() < fc.sales.diff().abs().mean() / 2  # far less day-to-day swing
    width = lambda lo, hi, mid: ((hi - lo) / mid).median()  # noqa: E731
    assert width(fc.smooth_low, fc.smooth_high, fc.smooth_sales) < width(fc.low, fc.high, fc.sales)
    assert (fc.smooth_low >= 0).all()


def test_forecast_from_a_start_date_after_the_data_learns_from_all_of_it(dataset):
    daily = dataset["daily"]
    last = daily.index.max()
    start = last + pd.Timedelta(days=100)
    fc = forecast.sales_forecast(daily, 7, "seasonal_blend", start=start)
    assert fc.origin == last and fc.train_start == daily.index.min()  # every day of data learned from
    assert fc.sales.index[0] == start and len(fc.sales) == 7 and fc.lead_days == 100 and len(fc.transactions) == 7
    # the same days as part of one long forecast from the last day of data
    whole = forecast.sales_forecast(daily, 106, "seasonal_blend")
    pd.testing.assert_series_equal(fc.sales, whole.sales.iloc[99:], check_freq=False)
    assert fc.actual.isna().all() and (fc.low <= fc.sales).all() and (fc.sales <= fc.high).all()


def test_forecast_from_a_start_date_inside_the_data(dataset):
    daily = dataset["daily"]
    start = daily.index.max() - pd.Timedelta(days=10)
    fc = forecast.sales_forecast(daily, 30, "seasonal_blend", start=start)
    assert fc.origin == start - pd.Timedelta(days=1) and fc.sales.index[0] == start and fc.lead_days == 1
    assert fc.actual.iloc[:11].notna().all() and fc.actual.iloc[11:].isna().all()


def test_likely_range_is_tested_as_far_ahead_as_the_forecast(dataset):
    """A forecast starting 90 days after the data gets its range from tests scored 90-119 days ahead of their data."""
    daily = dataset["daily"]
    far = forecast.sales_forecast(daily, 30, "seasonal_blend", start=daily.index.max() + pd.Timedelta(days=90))
    bt = forecast._at_lead(forecast.walk_forward("seasonal_blend", daily["Net Sales"], 119, windows=4), 90, 119)
    lead = (bt.errors.index - pd.DatetimeIndex(bt.errors["origin"])).days
    assert far.range_tested and lead.min() >= 90 and lead.max() <= 119
    assert far.rel_sd == pytest.approx(bt.rel_sd) and far.mape == pytest.approx(bt.mape)
    # too little history to test that far ahead: the next-days range, flagged as untested
    short = forecast.sales_forecast(daily.iloc[-400:], 30, "seasonal_blend", start=daily.index.max() + pd.Timedelta(days=90))
    assert not short.range_tested and (short.high > short.sales).all()


@pytest.mark.parametrize("reach, level", [(30, "ok"), (90, "ok"), (91, "warn"), (365, "warn"), (366, "far")])
def test_staleness(reach, level):
    last = pd.Timestamp("2026-08-31")
    end = last + pd.Timedelta(days=reach)
    s = forecast.staleness(last, end - pd.Timedelta(days=6), end)
    assert s.level == level and s.reach_days == reach and s.gap_days == max(reach - 7, 0)


def test_staffing_and_prep_follow_the_start_date(dataset):
    daily = dataset["daily"]
    last = daily.index.max()
    later = last + pd.Timedelta(days=60)
    assert forecast.prep_list(dataset["items"], last, n=3, start=later) != forecast.prep_list(dataset["items"], last, n=3)
    grid = forecast.staffing_grid(dataset["tx"], daily["Transactions"], last, start=later)
    assert grid.values.sum() > 0


def test_dashboard_centres_on_the_latest_data_once_it_is_old(monkeypatch):
    from datetime import date

    from frontend import controls
    monkeypatch.setattr(controls, "today", lambda: date(2026, 12, 10))
    assert controls.dashboard_anchor(date(2026, 12, 6)) == date(2026, 12, 10)  # recent: today, gap forecast
    assert controls.dashboard_anchor(date(2026, 12, 3)) == date(2026, 12, 10)  # exactly a week: still today
    assert controls.dashboard_anchor(date(2026, 8, 31)) == date(2026, 8, 31)   # months old: the latest data
