"""The analyst's answers (table or chart first, the other a tab away) and their "Open <page>" buttons: which page
an answer points to, and that the buttons work."""

from __future__ import annotations

from datetime import date

from services.analyst.routes import Route, page_for, parse_call, routes
from services.metrics import fmt_call
from tests.test_app_smoke import APP, TIMEOUT, _no_exceptions, open_analyst, point_app_at  # noqa: F401 (fixture)


def test_parse_call_reads_what_fmt_call_writes():
    text = fmt_call("metric_by", metric="net_sales", start="2024-11-01", end="2024-11-30", by="week")
    assert parse_call(text) == ("metric_by", {"metric": "net_sales", "start": "2024-11-01", "end": "2024-11-30",
                                              "by": "week"})
    assert parse_call("not a call") is None


def test_each_kind_of_call_has_a_page():
    assert page_for("refunds_by_reason", {}) == "Refunds"
    assert page_for("metric_by", {"metric": "refunds", "by": "week"}) == "Refunds"
    assert page_for("top_items", {}) == page_for("metric_by", {"metric": "net_sales", "by": "category"}) == "Items"
    assert page_for("metric_by", {"metric": "avg_ticket", "by": "daypart"}) == "Seasonality"
    assert page_for("anomalies", {}) == page_for("metric_by", {"metric": "net_sales", "by": "week"}) == "Overview"


def test_routes_rank_pages_and_cover_their_dates():
    calls = [fmt_call("metric_by", metric="net_sales", start="2024-11-01", end="2024-11-30", by="week"),
             fmt_call("metric_by", metric="transactions", start="2024-10-01", end="2024-11-30", by="week"),
             fmt_call("refunds_by_reason", start="2024-11-01", end="2024-11-30"),
             fmt_call("metric_by", metric="net_sales", start="2024-11-01", end="2024-11-30", by="weekday")]
    assert routes(calls) == [Route("Overview", date(2024, 10, 1), date(2024, 11, 30)),
                             Route("Refunds", date(2024, 11, 1), date(2024, 11, 30))]  # at most two
    assert routes([fmt_call("compare_periods", metric="tips", a_start="2026-07-01", a_end="2026-07-31",
                            b_start="2025-07-01", b_end="2025-07-31")]) == [
        Route("Overview", date(2025, 7, 1), date(2026, 7, 31))]
    assert routes([]) == []


def test_answers_show_table_or_chart_first_and_open_the_page(point_app_at, data_dir):  # noqa: F811
    from streamlit.testing.v1 import AppTest
    point_app_at(data_dir)
    at = open_analyst(AppTest.from_file(APP, default_timeout=TIMEOUT).run())
    at.chat_input(key="analyst_input").set_value("Why were there refunds in July 2026?").run()
    _no_exceptions(at)
    assert [t.label for t in at.tabs] == ["Table", "Chart"]  # a question for numbers: the table first
    assert at.dataframe and any("Calculated with" in m.value for m in at.markdown)
    at.chat_input(key="analyst_input").set_value("Chart net sales by month this year").run()
    _no_exceptions(at)
    assert [t.label for t in at.tabs][-2:] == ["Chart", "Data"]  # a question for a picture: the chart first

    go = [b for b in at.button if b.key and b.key.startswith("chat_go_0_")]
    assert go, "the answer should offer a page"
    go[0].click().run()
    _no_exceptions(at)
    assert at.session_state.period == "Custom"  # the page opens on the answer's dates
    start, end = at.session_state.custom_range
    assert start <= end and start >= date(2024, 9, 1)


def test_pin_an_answer_to_the_dashboard(point_app_at, data_dir):  # noqa: F811
    from streamlit.testing.v1 import AppTest
    point_app_at(data_dir)
    at = open_analyst(AppTest.from_file(APP, default_timeout=TIMEOUT).run())
    assert at.session_state._current_page == "Analyst"
    at.chat_input(key="analyst_input").set_value("Top 5 items in July 2026").run()
    _no_exceptions(at)
    at.button(key="pin_0_Overview").click().run()
    _no_exceptions(at)
    (pinned,) = at.session_state.pins["local"]
    assert pinned["page"] == "Overview" and pinned["question"] == "Top 5 items in July 2026" and pinned["tables"]
    assert not [b for b in at.button if b.key == "pin_0_Overview"]  # shown as pinned now, not offered again


def test_focus_is_sent_to_the_ai_model_only_when_narrowed():
    from frontend.views import analyst
    import streamlit as st
    st.session_state.clear()
    st.session_state["analyst_focus"] = list(analyst.FOCUS)
    assert analyst._focus_note() == []
    st.session_state["analyst_focus"] = ["Items", "Refunds"]
    note = analyst._focus_note()
    assert note[0]["content"] == "For this conversation, focus on: items, refunds." and note[1]["role"] == "assistant"


def test_wants_chart():
    from frontend.views.analyst import wants_chart
    assert wants_chart("Plot net sales by month") and wants_chart("show me the trend for lattes")
    assert not wants_chart("Top 10 items in July") and not wants_chart("Why were there refunds?")
