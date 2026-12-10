"""Run the real Streamlit app and every data page headlessly (streamlit.testing) and fail on any exception."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "frontend" / "app.py")
TIMEOUT = 120

PAGES = ["overview", "items", "expenses", "refunds", "forecast", "seasonality", "reports", "cumulative", "settings"]


def open_analyst(at: AppTest) -> AppTest:
    """Open the AI Analyst page: the corner button opens the small analyst window, which links to the full page."""
    at.button(key="analyst_toggle").click().run()
    at.button(key="analyst_open_page").click().run()
    return at


def test_corner_button_opens_the_analyst_over_the_page(point_app_at, data_dir):
    """The corner button asks from a small window without leaving the page; the chat carries over to the page."""
    point_app_at(data_dir)
    at = AppTest.from_file(APP, default_timeout=TIMEOUT).run()
    at.button(key="analyst_toggle").click().run()
    at.chat_input(key="analyst_mini_input").set_value("Net sales by month this year").run()
    _no_exceptions(at)
    assert at.session_state._current_page == "Overview" and len(at.session_state.analyst_log) == 1
    at.button(key="analyst_open_page").click().run()
    _no_exceptions(at)
    assert at.session_state._current_page == "Analyst"
    assert any("Net sales by month this year" in m.value for m in at.markdown)


def wait_for_data(at: AppTest) -> AppTest:
    """Signed in, the business's data loads in the background; wait for it, then show the page with it."""
    if "_load_job" in at.session_state:
        at.session_state["_load_job"].wait(120)
        at.run()
    return at


def brand(at: AppTest) -> str:
    """The name at the top of the sidebar: the selected business, drawn into the logo next to the mark."""
    import html as _html

    from frontend import theme as T
    acct = at.session_state["account"]
    name = acct.business(at.session_state["business_id"])["name"]
    logo, _ = T.logo_files(name)
    return name if _html.escape(name) in open(logo, encoding="utf-8").read() else ""


def _no_exceptions(at: AppTest) -> None:
    assert not at.exception, [e.value for e in at.exception]


@pytest.fixture
def point_app_at(monkeypatch):
    """Make the app's local data/ folder be the given directory (Supabase keys off -> local mode)."""
    import services.ingestion as ingestion
    for k in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)

    def point(path: Path) -> None:
        monkeypatch.setattr(ingestion, "DATA_DIR", path)
    return point


def test_app_without_data_shows_welcome(point_app_at, tmp_path):
    point_app_at(tmp_path)
    at = AppTest.from_file(APP, default_timeout=TIMEOUT).run()
    _no_exceptions(at)
    assert any("Welcome to Databased" in m.value for m in at.markdown)


def test_app_with_data_runs_overview_and_analyst(point_app_at, data_dir):
    point_app_at(data_dir)
    at = AppTest.from_file(APP, default_timeout=TIMEOUT).run()
    _no_exceptions(at)
    assert not any("Welcome to Databased" in m.value for m in at.markdown)

    # Open the analyst's drawer and ask through its chat box (rule-based planner: no API key)
    open_analyst(at)
    at.chat_input(key="analyst_input").set_value("Why was August slow?").run()
    _no_exceptions(at)
    assert len(at.session_state.analyst_log) == 1


def _page_script(page: str, data_dir: str, root: str) -> None:
    """Runs inside AppTest: build the same Ctx as app.py and render one page under it."""
    import importlib
    import sys
    from datetime import date
    from pathlib import Path

    sys.path.insert(0, root)
    import streamlit as st

    from frontend import theme as T
    from frontend.session import load_dataset
    from frontend.views import analyst
    from services.expenses import sample_book
    from services.ingestion import signature
    from tests.conftest import LAST_90, build_ctx

    if data_dir.startswith("registry:"):  # a dataset prepared by the test (e.g. loaded from the database)
        from tests.registry import DATASETS
        ds = DATASETS[data_dir.removeprefix("registry:")]
    else:
        d = Path(data_dir)
        tx_src = [(p.name, p) for p in sorted((d / "transactions").glob("*.csv"))]
        it_src = [(p.name, p) for p in sorted((d / "items").glob("*.csv"))]
        ds = load_dataset((signature(tx_src), signature(it_src)), tx_src, it_src)
    ctx = build_ctx(ds, *LAST_90)
    st.session_state.setdefault("expenses", sample_book(date(2024, 9, 1)))  # exercise the profit paths
    st.session_state._ctx = ctx
    T.inject()
    if page != "settings":
        analyst.floating_button()  # (nothing without the app's page list; the Analyst page has its own tests)
    importlib.import_module(f"frontend.views.{page}").render(ctx)


@pytest.mark.parametrize("page", PAGES)
def test_page_renders(page, data_dir):
    at = AppTest.from_function(_page_script, args=(page, str(data_dir), str(ROOT)), default_timeout=TIMEOUT).run()
    _no_exceptions(at)
    assert any('class="page-h"' in m.value for m in at.markdown), "page header never rendered"


def _data_page_script(root: str) -> None:
    import sys
    sys.path.insert(0, root)
    from frontend import theme as T
    from frontend.views import data
    T.inject()
    data.render()


def test_data_page_renders_without_data(point_app_at, tmp_path):
    point_app_at(tmp_path)
    at = AppTest.from_function(_data_page_script, args=(str(ROOT),), default_timeout=TIMEOUT).run()
    _no_exceptions(at)
    assert any("Square exports" in m.value for m in at.markdown) and not at.button  # nothing picked: no Load button


def test_files_loaded_on_the_data_page_feed_the_app(point_app_at, tmp_path, data_dir):
    point_app_at(tmp_path)  # empty data/ folder: only the loaded files count
    at = AppTest.from_file(APP, default_timeout=TIMEOUT)
    at.session_state._local_sources = tuple(
        [(p.name, p.read_bytes()) for p in sorted((data_dir / kind).glob("*-2026-07-01-*.csv"))]
        for kind in ("transactions", "items"))
    at.run()
    _no_exceptions(at)
    assert not any("Welcome to Databased" in m.value for m in at.markdown)


def test_data_page_shows_the_data_first(point_app_at, tmp_path, data_dir):
    from services.ingestion import load_dataset, local_sources
    import services.ingestion as ingestion
    point_app_at(data_dir)
    ds = load_dataset(local_sources("transactions"), local_sources("items"))
    point_app_at(tmp_path)
    at = AppTest.from_function(_data_page_script, args=(str(ROOT),), default_timeout=TIMEOUT)
    at.session_state._ds = ds
    at.run()
    _no_exceptions(at)
    html = " ".join(m.value for m in at.markdown)
    assert ingestion.DATA_DIR == tmp_path
    assert html.index("Months loaded") < html.index("Add data")  # what's loaded comes before adding more
    assert html.count('class="cov both"') >= 20 and "Data quality" not in html
    assert not at.dataframe  # the review table only appears once files are picked
    assert len(at.get("file_uploader")) == 2


def _summary_script(root: str) -> None:
    import sys
    sys.path.insert(0, root)
    from frontend.views import login
    from services.dataset import NO_SALE_YET, UploadResult
    login.upload_summary([UploadResult("tx.csv", "transactions", saved=120, rejected=1, reasons={"Bad date": 1}),
                          UploadResult("items.csv", "items", saved=300, rejected=2, reasons={NO_SALE_YET: 2})])


def test_upload_summary_explains_skipped_rows():
    at = AppTest.from_function(_summary_script, args=(str(ROOT),), default_timeout=TIMEOUT).run()
    _no_exceptions(at)
    (ok,) = at.success
    assert "420 rows, 3 skipped" in ok.value and "Data quality" not in ok.value
    assert at.expander[0].label == "Why 3 rows were skipped"
    text = " ".join(m.value for m in at.expander[0].markdown)
    assert "**2** · Item rows whose sale isn't uploaded yet" in text and "**1** · Bad date" in text


def test_add_a_regular_cost_as_an_estimate(data_dir):
    """Expenses → Regular costs: rent per month goes into the book as an estimated monthly row."""
    at = AppTest.from_function(_page_script, args=("expenses", str(data_dir), str(ROOT)), default_timeout=TIMEOUT).run()
    before = len(at.session_state.expenses)
    at.selectbox(key="rc_cat").set_value("Rent")
    at.number_input(key="rc_amount").set_value(3200.0)
    at.selectbox(key="rc_freq").set_value("Monthly")
    at.text_input(key="rc_desc").set_value("Storefront lease")
    next(b for b in at.button if b.label == "Add estimate").click().run()
    _no_exceptions(at)
    book = at.session_state.expenses
    assert len(book) == before + 1
    row = book.iloc[-1]
    assert (row["Category"], row["Description"], row["Amount"], row["Frequency"], row["Status"]) == \
        ("Rent", "Storefront lease", 3200.0, "Monthly", "Estimated")
    assert row["Start Date"] is not None and pd.isna(row["End Date"])


def test_regular_cost_needs_an_amount(data_dir):
    at = AppTest.from_function(_page_script, args=("expenses", str(data_dir), str(ROOT)), default_timeout=TIMEOUT).run()
    before = len(at.session_state.expenses)
    next(b for b in at.button if b.label == "Add estimate").click().run()
    _no_exceptions(at)
    assert len(at.session_state.expenses) == before
    assert any("Enter an amount" in w.value for w in at.warning)


def test_delete_a_single_expense(data_dir):
    """Expenses → Expense book: tick one row's Delete box, press Delete, and only that row leaves the book."""
    at = AppTest.from_function(_page_script, args=("expenses", str(data_dir), str(ROOT)), default_timeout=TIMEOUT).run()
    for amount, desc in ((3200.0, "Test lease 1"), (90.0, "Test lease 2")):
        at.selectbox(key="rc_cat").set_value("Rent")
        at.number_input(key="rc_amount").set_value(amount)
        at.text_input(key="rc_desc").set_value(desc)
        next(b for b in at.button if b.label == "Add estimate").click().run()
    book = at.session_state.expenses
    assert not any(b.key == "exp_delete" for b in at.button)  # nothing ticked: no Delete button
    gone = int(book.index[book["Description"] == "Test lease 1"][0])
    at.session_state["exp_editor"] = {"edited_rows": {gone: {"Delete": True}}, "added_rows": [], "deleted_rows": []}
    at.run()
    _no_exceptions(at)
    btn = next(b for b in at.button if b.key == "exp_delete")
    assert btn.label == "Delete 1 expense"
    btn.click().run()
    _no_exceptions(at)
    left = at.session_state.expenses
    assert len(left) == len(book) - 1
    assert "Test lease 1" not in left["Description"].tolist() and "Test lease 2" in left["Description"].tolist()
    assert not any(b.key == "exp_delete" for b in at.button)


def _read_only_script(page: str, data_dir: str, root: str) -> None:
    import sys
    sys.path.insert(0, root)
    from frontend import session
    from tests.test_app_smoke import _page_script
    real, session.can_edit = session.can_edit, lambda: False  # a viewer: no Edit expenses
    try:
        _page_script(page, data_dir, root)
    finally:
        session.can_edit = real


def test_without_edit_rights_the_expense_book_says_why(data_dir):
    """A viewer sees the book greyed out with a reason, and can't load a CSV into it."""
    at = AppTest.from_function(_read_only_script, args=("expenses", str(data_dir), str(ROOT)),
                               default_timeout=TIMEOUT).run()
    _no_exceptions(at)
    assert any("not change them" in i.value for i in at.info)
    assert next(b for b in at.button if b.label == "Sample data").disabled
