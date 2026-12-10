"""Golden renders: what every data page shows (tile text, tables, chart data) must not change unintentionally.

Each page is rendered headlessly on the fixture data and its visible output is compared with tests/snapshots/.
Chart specs are stored as a hash plus a readable outline (trace names and sizes), which keeps the snapshot small
while still catching any change in a plotted number. After an intended visual or numeric change:
UPDATE_SNAPSHOTS=1 pytest tests/test_page_golden.py, and review the diff.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from tests.conftest import DATA_MAX
from tests.snapshot import assert_snapshot, canon
from tests.test_app_smoke import ROOT, TIMEOUT, _page_script

DATA_PAGES = ["overview", "items", "expenses", "refunds", "forecast", "seasonality", "reports"]


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch):
    """The Dashboard's chart is centred on today: pin today to the day after the test data ends, so the recording
    doesn't change from one day to the next."""
    from frontend import controls
    monkeypatch.setattr(controls, "today", lambda: DATA_MAX + timedelta(days=1))


@pytest.fixture(autouse=True)
def _exact_forecasts(monkeypatch):
    """Record pages with the seasonal blend, which is plain arithmetic: the fitted models (gradient boosting, the
    default in the app) differ in their last digits from one computer to the next, which changes formatted
    figures by a dollar and the chart data hashes, so a recording made on one machine would fail on another."""
    monkeypatch.setenv("FORECAST_DEFAULT", "seasonal_blend")


def _chart_outline(spec: str) -> dict:
    """The chart's trace list, plus a hash of its whole spec with the data decoded and floats rounded like every
    other snapshot value, so last-bit float noise (which differs between machines) doesn't change it."""
    fig = json.loads(spec)
    stable = json.dumps(canon(_decode(fig)), sort_keys=True, ensure_ascii=False)
    return {"sha": hashlib.sha256(stable.encode()).hexdigest()[:16],
            "traces": [{"type": t.get("type", "scatter"), "name": t.get("name"),
                        "n": len(t["x"]) if isinstance(t.get("x"), list) else None} for t in fig.get("data", [])]}


def _app(page: str, data_dir) -> AppTest:
    at = AppTest.from_function(_page_script, args=(page, str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
    if page == "forecast":  # forecasts start today by default: pin the start so the render doesn't change daily
        at.session_state["fc_start"] = DATA_MAX + timedelta(days=1)
    return at.run()


def _render(page: str, data_dir) -> dict:
    at = _app(page, data_dir)
    assert not at.exception, [e.value for e in at.exception]
    return {
        "markdown": [m.value for m in at.markdown if "<style>" not in m.value],
        "captions": [c.value for c in at.caption],
        "info": [i.value for i in at.info] + [w.value for w in at.warning],
        "dataframes": [df.value for df in at.dataframe],
        "charts": [_chart_outline(c.proto.spec) for c in at.get("plotly_chart")],
    }


def _decode(x):
    """Plotly stores numeric arrays as {"dtype", "bdata"(base64), "shape"?}; turn them back into lists."""
    import base64

    import numpy as np
    if isinstance(x, dict):
        if "bdata" in x and "dtype" in x:
            arr = np.frombuffer(base64.b64decode(x["bdata"]), dtype=np.dtype(x["dtype"]))
            if "shape" in x:
                arr = arr.reshape([int(n) for n in str(x["shape"]).split(",")])
            return arr.tolist()
        return {k: _decode(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_decode(v) for v in x]
    return x


def render_values(page: str, data_dir) -> dict:
    """Like _render, but with every chart's full data (decoded), for comparing two renders with a tolerance."""
    at = _app(page, data_dir)
    assert not at.exception, [e.value for e in at.exception]
    return {"markdown": [m.value for m in at.markdown if "<style>" not in m.value],
            "captions": [c.value for c in at.caption],
            "info": [i.value for i in at.info] + [w.value for w in at.warning],
            "dataframes": [df.value for df in at.dataframe],
            "charts": [_decode(json.loads(c.proto.spec)["data"]) for c in at.get("plotly_chart")]}


def assert_same_render(got: dict, expected: dict) -> None:
    from tests.snapshot import _diff, canon
    a, b = json.loads(json.dumps(canon(got))), json.loads(json.dumps(canon(expected)))
    assert (d := _diff(a, b)) is None, d


@pytest.mark.parametrize("page", DATA_PAGES)
def test_page_output_unchanged(page, data_dir):
    # The Forecast page's Compare models table holds fitted models' errors, which vary slightly across machines
    assert_snapshot(f"page_{page}", _render(page, data_dir), rel_tol=1e-3 if page == "forecast" else 1e-7)


def test_expense_draft_and_post(data_dir):
    """Describe a purchase, let the built-in parser draft it, change its date, add it as an estimate (the items
    don't add up to the stated total) and check what lands in the book."""
    at = AppTest.from_function(_page_script, args=("expenses", str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
    at.session_state["expenses"] = None  # start from an empty book (the page script would load the sample book)
    at.run()
    at.text_area[0].input("Went to Costco and bought 3 cases of cups for $24 each and a dozen eggs, "
                          "spent about $95")
    next(b for b in at.button if b.label == "Add expenses").click().run()
    assert not at.exception, [e.value for e in at.exception]
    draft = at.session_state["exp_queue"][0]
    chat_after_draft = list(at.session_state["exp_chat"])
    k = draft["id"]
    at.button(key=f"dr_change_{k}").click().run()
    at.date_input(key=f"dr_date_{k}").set_value(date(2026, 8, 15))  # otherwise defaults to today
    at.button(key=f"dr_done_{k}").click().run()
    at.button(key=f"dr_yes_{k}").click().run()  # "Add as estimate": the eggs have no price
    assert not at.exception, [e.value for e in at.exception]
    assert at.session_state["exp_queue"] == []
    assert_snapshot("expense_post", {"draft_lines": draft["lines"], "vendor": draft["vendor"],
                                     "stated_total": draft["stated_total"], "chat": chat_after_draft,
                                     "book": at.session_state["expenses"],
                                     "chat_after_post": list(at.session_state["exp_chat"])})


def test_receipts_queue_for_yes_or_no(data_dir, monkeypatch):
    """Claude finds two purchases: each waits for a yes or no, and only the yes reaches the book."""
    from frontend import session
    from services import expenses
    monkeypatch.setattr(session, "anthropic_ready", lambda: True)
    monkeypatch.setattr(session, "anthropic_key", lambda: "sk-test")
    monkeypatch.setattr(expenses, "read_purchases", lambda *a, **k: [
        {"vendor": "Target", "date": "2026-08-02", "stated_total": None,
         "lines": [{"Item": "Paper towels", "Qty": 2, "Unit price": 6.5, "Category": "Supplies", "Source": "stated"}]},
        {"vendor": "Counter Culture", "date": "2026-08-03", "stated_total": 43.5,
         "lines": [{"Item": "Espresso beans", "Qty": 3, "Unit price": 14.5, "Category": "Ingredients",
                    "Source": "stated"}]}])
    at = AppTest.from_function(_page_script, args=("expenses", str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
    at.session_state["expenses"] = None
    at.run()
    at.text_area[0].input("towels at Target, beans from Counter Culture")
    next(b for b in at.button if b.label == "Add expenses").click().run()
    first, second = at.session_state["exp_queue"]
    assert at.button(key="dr_all").label == "Add all 2"
    at.button(key=f"dr_no_{first['id']}").click().run()
    at.button(key=f"dr_yes_{second['id']}").click().run()
    assert not at.exception, [e.value for e in at.exception]
    book = at.session_state["expenses"]
    assert at.session_state["exp_queue"] == [] and list(book["Vendor"]) == ["Counter Culture"]
    assert list(book["Amount"]) == [43.5] and list(book["Status"]) == ["Confirmed"]


def test_changes_survive_a_second_change(data_dir):
    at = AppTest.from_function(_page_script, args=("expenses", str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
    at.session_state["expenses"] = None
    at.run()
    at.text_area[0].input("bought 2 bags of flour for $18 each")
    next(b for b in at.button if b.label == "Add expenses").click().run()
    k = at.session_state["exp_queue"][0]["id"]
    at.button(key=f"dr_change_{k}").click().run()
    at.text_input(key=f"dr_vendor_{k}").input("Restaurant Depot")
    at.button(key=f"dr_done_{k}").click().run()
    at.button(key=f"dr_change_{k}").click().run()  # open it again: the earlier edit is still there
    assert at.text_input(key=f"dr_vendor_{k}").value == "Restaurant Depot"
    at.button(key=f"dr_done_{k}").click().run()
    at.button(key=f"dr_yes_{k}").click().run()
    assert not at.exception, [e.value for e in at.exception]
    book = at.session_state["expenses"]
    assert list(book["Vendor"]) == ["Restaurant Depot"] and list(book["Amount"]) == [36.0]


def test_camera_starts_only_when_asked(data_dir):
    """The camera widget asks the browser for the camera when drawn, so it's drawn only after "Take a photo"."""
    at = AppTest.from_function(_page_script, args=("expenses", str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
    at.session_state["expenses"] = None
    at.run()
    assert not at.get("camera_input")
    at.button(key="exp_camera_open").click().run()
    assert len(at.get("camera_input")) == 1
    at.button(key="exp_camera_close").click().run()
    assert not at.get("camera_input") and not at.exception


def test_editing_a_read_receipt_updates_its_totals(data_dir, monkeypatch):
    """After a receipt is read, changing a quantity in the table changes the line total, the receipt total (it
    followed the lines, which added up to it) and what 'Yes, add' will book; a new row gets a quantity of 1."""
    from frontend import session
    from services import expenses
    monkeypatch.setattr(session, "anthropic_ready", lambda: True)
    monkeypatch.setattr(session, "anthropic_key", lambda: "sk-test")
    monkeypatch.setattr(expenses, "read_purchases", lambda *a, **k: [
        {"vendor": "Counter Culture", "date": "2026-08-03", "stated_total": 43.5,
         "lines": [{"Item": "Espresso beans", "Qty": 3, "Unit price": 14.5, "Category": "Ingredients",
                    "Source": "receipt"}]}])
    at = AppTest.from_function(_page_script, args=("expenses", str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
    at.session_state["expenses"] = None
    at.run()
    at.text_area[0].input("beans from Counter Culture")
    next(b for b in at.button if b.label == "Add expenses").click().run()
    k = at.session_state["exp_queue"][0]["id"]
    at.button(key=f"dr_change_{k}").click().run()
    # edit the table: 6 bags instead of 3, plus a new line typed with a price but no quantity
    at.session_state[f"dr_lines_{k}_0"] = {"edited_rows": {0: {"Qty": 6}},
                                           "added_rows": [{"Item": "Filters", "Unit price": 4.0}], "deleted_rows": []}
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.number_input(key=f"dr_total_{k}").value == 91.0  # 6 × 14.50 + 1 × 4.00, followed the lines
    assert any("$91.00" in m.value and "Items" in m.value for m in at.markdown)
    at.button(key=f"dr_done_{k}").click().run()
    assert at.button(key=f"dr_yes_{k}").label == "Yes, add $91.00"
    at.button(key=f"dr_yes_{k}").click().run()
    book = at.session_state["expenses"]
    assert sorted(book["Amount"]) == [4.0, 87.0] and set(book["Status"]) == {"Confirmed"}


def test_a_typed_receipt_total_stays_put(data_dir, monkeypatch):
    """Typing the receipt total by hand keeps it, and the difference shows as not itemized."""
    from frontend import session
    from services import expenses
    monkeypatch.setattr(session, "anthropic_ready", lambda: True)
    monkeypatch.setattr(session, "anthropic_key", lambda: "sk-test")
    monkeypatch.setattr(expenses, "read_purchases", lambda *a, **k: [
        {"vendor": "Depot", "date": "2026-08-03", "stated_total": 20.0,
         "lines": [{"Item": "Cups", "Qty": 2, "Unit price": 10.0, "Category": "Supplies", "Source": "receipt"}]}])
    at = AppTest.from_function(_page_script, args=("expenses", str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
    at.session_state["expenses"] = None
    at.run()
    at.text_area[0].input("cups from Depot")
    next(b for b in at.button if b.label == "Add expenses").click().run()
    k = at.session_state["exp_queue"][0]["id"]
    at.button(key=f"dr_change_{k}").click().run()
    at.number_input(key=f"dr_total_{k}").set_value(25.0).run()  # the printed total, typed in
    at.session_state[f"dr_lines_{k}_0"] = {"edited_rows": {0: {"Qty": 1}}, "added_rows": [], "deleted_rows": []}
    at.run()
    assert at.number_input(key=f"dr_total_{k}").value == 25.0  # not overwritten by the lines
    assert any("Not itemized" in m.value and "$15.00" in m.value for m in at.markdown)


def test_tidy_draft_lines():
    import pandas as pd

    from services.expenses import lines_total, tidy_draft_lines
    raw = pd.DataFrame([{"Item": "Beans", "Qty": "3", "Unit price": "14.5", "Category": "Ingredients", "Source": "receipt"},
                        {"Item": "Filters", "Qty": None, "Unit price": 4, "Category": None, "Source": None},
                        {"Item": "", "Qty": None, "Unit price": None, "Category": None, "Source": None}])
    df = tidy_draft_lines(raw)
    assert list(df["Item"]) == ["Beans", "Filters"]  # the blank row is dropped
    assert list(df["Qty"]) == [3.0, 1.0] and list(df["Category"]) == ["Ingredients", "Other"]
    assert list(df["Source"]) == ["receipt", "manual"] and lines_total(df) == 47.5


def _stale_dashboard(data_dir: str, root: str) -> None:
    """The Dashboard on Dec 10 with sales uploaded only through Aug 31."""
    import sys
    from datetime import date, timedelta
    from pathlib import Path
    sys.path.insert(0, root)
    import streamlit as st

    from frontend import controls
    from frontend import theme as T
    from frontend.session import load_dataset
    from frontend.views import overview
    from services.ingestion import signature
    from tests.conftest import build_ctx
    d = Path(data_dir)
    tx = [(p.name, p) for p in sorted((d / "transactions").glob("*.csv"))]
    it = [(p.name, p) for p in sorted((d / "items").glob("*.csv"))]
    ds = load_dataset((signature(tx), signature(it)), tx, it)
    today = date(2026, 12, 10)
    controls.today = lambda: today
    st.session_state.setdefault("dash_view", st.session_state.get("_view", "week"))
    T.inject()
    overview.render(build_ctx(ds, today - timedelta(days=45), today))


def test_before_today_only_real_sales_are_shown(data_dir):
    from frontend import controls
    real_today = controls.today
    try:
        for view in ("week", "around"):
            at = AppTest.from_function(_stale_dashboard, args=(str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
            at.session_state["_view"] = view
            at.run()
            assert not at.exception, [e.value for e in at.exception]
            chart = json.loads(at.get("plotly_chart")[0].proto.spec)
            names = [tr.get("name", "") for tr in chart["data"]]
            assert not any("stimated" in n for n in names), names  # nothing before today is an estimate
            assert "No sales uploaded" in names and any("orecast" in n for n in names)
            tiles = " ".join(m.value for m in at.markdown)
            assert "no sales uploaded yet" in tiles  # not $0
            assert any("left out, not estimated" in c.value for c in at.caption)
    finally:
        controls.today = real_today
