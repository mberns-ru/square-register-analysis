"""Golden renders: what every data page shows (tile text, tables, chart data) must not change unintentionally.

Each page is rendered headlessly on the fixture data and its visible output is compared with tests/snapshots/.
Chart specs are stored as a hash plus a readable outline (trace names and sizes), which keeps the snapshot small
while still catching any change in a plotted number. After an intended visual or numeric change:
UPDATE_SNAPSHOTS=1 pytest tests/test_page_golden.py, and review the diff.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from tests.snapshot import assert_snapshot
from tests.test_app_smoke import ROOT, TIMEOUT, _page_script

DATA_PAGES = ["overview", "items", "expenses", "refunds", "forecast", "seasonality", "reports"]


def _chart_outline(spec: str) -> dict:
    fig = json.loads(spec)
    return {"sha": hashlib.sha256(spec.encode()).hexdigest()[:16],
            "traces": [{"type": t.get("type", "scatter"), "name": t.get("name"),
                        "n": len(t["x"]) if isinstance(t.get("x"), list) else None} for t in fig.get("data", [])]}


def _render(page: str, data_dir) -> dict:
    at = AppTest.from_function(_page_script, args=(page, str(data_dir), str(ROOT)), default_timeout=TIMEOUT).run()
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
    at = AppTest.from_function(_page_script, args=(page, str(data_dir), str(ROOT)), default_timeout=TIMEOUT).run()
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
    """Describe a purchase, let the built-in parser draft it, post it, and check what lands in the book."""
    at = AppTest.from_function(_page_script, args=("expenses", str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
    at.session_state["expenses"] = None  # start from an empty book (the page script would load the sample book)
    at.run()
    at.text_area[0].input("Went to Costco and bought 3 cases of cups for $24 each and a dozen eggs, "
                          "spent about $95")
    next(b for b in at.button if b.label == "Draft it").click().run()
    assert not at.exception, [e.value for e in at.exception]
    draft = at.session_state["draft"]
    chat_after_draft = list(at.session_state["exp_chat"])
    at.date_input(key="dr_date").set_value(date(2026, 8, 15))  # otherwise defaults to today
    next(b for b in at.button if b.label == "Post anyway").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert_snapshot("expense_post", {"draft_lines": draft["lines"], "vendor": draft["vendor"],
                                     "stated_total": draft["stated_total"], "chat": chat_after_draft,
                                     "book": at.session_state["expenses"],
                                     "chat_after_post": list(at.session_state["exp_chat"])})
