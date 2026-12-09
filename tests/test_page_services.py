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
