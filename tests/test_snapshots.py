"""Pin today's numbers before the refactor (Steps 2-5 must keep every one of these passing unchanged).

Each test runs current code on the made-up fixture exports and compares the result with tests/snapshots/*.json.
Where a function will move during the refactor, only the import at the top of the test changes; the snapshot
must not.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from tests.conftest import DATA_MAX, JULY_2025, JULY_2026, LAST_90, MARCH_2026, build_ctx
from tests.snapshot import assert_snapshot

iso = date.isoformat


# Ingestion ---------------------------------------------------------------------------------
def test_load_reports(dataset):
    assert_snapshot("load_reports", {"transactions": dataset["tx_report"], "items": dataset["items_report"]})


def test_cleaned_frames(dataset):
    """Shape, columns and column totals of the cleaned frames (full frames would be megabytes)."""
    out = {}
    for kind in ("tx", "items"):
        df = dataset[kind]
        num = df.select_dtypes("number")
        out[kind] = {"rows": len(df), "columns": list(df.columns), "sums": num.sum().round(4).to_dict(),
                     "first_day": df["Day"].min(), "last_day": df["Day"].max(),
                     "dayparts": df["Daypart"].value_counts().sort_index().to_dict()}
    assert_snapshot("cleaned_frames", out)


def test_daily_table(dataset):
    assert_snapshot("daily_table", dataset["daily"])


def test_ctx_prior_range_and_label(ctx):
    assert_snapshot("ctx_helpers", {"prior_range": ctx.prior_range(), "label": ctx.range_label(),
                                    "has_tx": ctx.has_tx, "has_items": ctx.has_items})


def test_parse_money():
    from utils.money import parse_money
    s = pd.Series(["$1,234.50", "-$3.00", "($3.00)", "$0.00", "", "abc", "12"])
    assert parse_money(s).tolist() == [1234.5, -3.0, -3.0, 0.0, 0.0, 0.0, 12.0]


# Approved metric functions -----------------------------------------------------------------
def test_metric_total(metrics):
    from services.metrics import METRICS
    out = {f"{m}|{a}|{b}": metrics.metric_total(m, iso(a), iso(b))
           for m in METRICS for a, b in (LAST_90, MARCH_2026, JULY_2025)}
    assert_snapshot("metric_total", out)


@pytest.mark.parametrize("by", ["day", "week", "month", "weekday", "daypart", "hour", "category", "item",
                                "dining_option"])
def test_metric_by(metrics, by):
    from services.metrics import METRICS
    out = {m: metrics.metric_by(m, iso(MARCH_2026[0]), iso(MARCH_2026[1]), by) for m in METRICS}
    assert_snapshot(f"metric_by_{by}", out)


def test_compare_periods(metrics):
    a, b = JULY_2026, JULY_2025
    out = {f"{m}|{by}": metrics.compare_periods(m, iso(a[0]), iso(a[1]), iso(b[0]), iso(b[1]), by)
           for m in ("net_sales", "transactions", "avg_ticket", "units", "refunds")
           for by in ("none", "weekday", "category")}
    assert_snapshot("compare_periods", out)


def test_top_items_and_movers(metrics):
    out = {"top_sales": metrics.top_items(iso(LAST_90[0]), iso(LAST_90[1]), 10, "net_sales"),
           "top_units": metrics.top_items(iso(LAST_90[0]), iso(LAST_90[1]), 5, "units"),
           "movers": metrics.item_movers(iso(JULY_2026[0]), iso(JULY_2026[1]), iso(JULY_2025[0]),
                                         iso(JULY_2025[1]), 5)}
    assert_snapshot("top_items_movers", out)


def test_anomalies_refunds_best_worst(metrics):
    year = (iso(date(2025, 9, 1)), iso(DATA_MAX))
    out = {"anomalies_28_2": metrics.anomalies(*year, window=28, threshold=2.0),
           "anomalies_56_2.5": metrics.anomalies(*year, window=56, threshold=2.5),
           "refunds_by_reason": metrics.refunds_by_reason(*year),
           "best_worst": metrics.best_worst_days(iso(LAST_90[0]), iso(LAST_90[1]), 3)}
    assert_snapshot("anomalies_refunds_best_worst", out)


def test_registry_and_tool_specs():
    from services.metrics import REGISTRY, tool_specs
    assert sorted(REGISTRY) == ["anomalies", "basket_pairs", "best_worst_days", "compare_periods", "correlations",
                                "item_movers", "menu_engineering", "metric_by", "metric_cross", "metric_total",
                                "price_scenario", "refunds_by_reason", "run_python", "sales_drivers", "top_items"]
    assert_snapshot("tool_specs", tool_specs())


def test_call_rejects_unapproved(metrics):
    from services.metrics import call
    with pytest.raises(ValueError):
        call(metrics, "drop_table", start="2026-01-01")


# Forecast -----------------------------------------------------------------------------------
def test_forecast_and_backtest(dataset):
    from services.ml.base import backtest
    from services.ml.seasonal_blend import SeasonalBlend, month_index
    s = dataset["daily"]["Net Sales"]
    model = SeasonalBlend()
    out = {"month_index": month_index(s), "forecast_28": model.forecast(s, s.index.max(), 28)}
    for h in (14, 28):
        bt = backtest(model, s, h)
        out[f"backtest_{h}"] = {"mape": bt.mape, "rel_sd": bt.rel_sd, "rows": len(bt.errors)}
    assert_snapshot("forecast", out)


# Expenses and profit -----------------------------------------------------------------------
def test_expense_allocation():
    from services.expenses import daily_allocation, sample_book
    book = sample_book(date(2024, 9, 1))
    one_off = pd.DataFrame([{"Category": "Equipment", "Description": "Grinder", "Vendor": "", "Amount": 899.0,
                             "Frequency": "One-time", "Start Date": date(2026, 7, 15), "End Date": None,
                             "Status": "Confirmed"}])
    alloc = daily_allocation(pd.concat([book, one_off], ignore_index=True), *JULY_2026)
    assert_snapshot("expense_allocation", {"book": book, "allocation": alloc})


def test_profit_and_loss(dataset):
    from services import reports
    from services.expenses import sample_book
    book = sample_book(date(2024, 9, 1))
    ctx = build_ctx(dataset, *LAST_90)
    out = {"pl_last_90": reports.profit_and_loss(ctx.daily, ctx.start, ctx.end, book),
           "pl_full_months": reports.full_month_pl(ctx.daily_all, book)}
    assert_snapshot("profit_and_loss", out)


def test_monthly_report_html(dataset):
    """The printable report for two months (hash of the exact HTML, plus its length for a readable diff)."""
    import hashlib
    from services import reports
    from services.expenses import sample_book
    colors = {"GOOD": "#3BA776", "BAD": "#E0644A", "MUTED": "#555", "CANVAS": "#EEE", "INK": "#111", "GRID": "#DDD"}
    full = reports.full_month_pl(dataset["daily"], sample_book(date(2024, 9, 1)))
    out = {}
    for mo in ("2026-07", "2025-12"):
        html = reports.month_report_html(dataset["tx"], dataset["items"], pd.Period(mo, "M"), full, colors)
        out[mo] = {"sha": hashlib.sha256(html.encode()).hexdigest()[:16], "length": len(html)}
    assert_snapshot("monthly_report_html", out)


DRAFTS = [
    "6 gallons of milk and two bags of flour, about $140",
    "Went to Costco and bought 3 cases of cups for $24 each and a dozen eggs",
    "Paid the electric bill, came to $212.40",
    "two boxes of lids at $18.50 each from Restaurant Depot",
]


@pytest.mark.parametrize("text", DRAFTS)
def test_expense_drafting(text):
    from services.expenses import draft_from_text, draft_summary, sample_book
    d = draft_from_text(text, sample_book(date(2024, 9, 1)))
    # same list -> table conversion as frontend/views/expenses.py::_start_draft
    lines = pd.DataFrame(d["lines"], columns=["Item", "Qty", "Unit price", "Category", "Source"])
    lines["Qty"] = pd.to_numeric(lines["Qty"], errors="coerce").fillna(1.0)
    lines["Unit price"] = pd.to_numeric(lines["Unit price"], errors="coerce")
    out = {"draft": d, "summary": draft_summary(lines, d["stated_total"])}
    assert_snapshot(f"expense_draft_{DRAFTS.index(text):02d}", {"text": text, **out})


# AI analyst (rule-based planner) -----------------------------------------------------------
QUESTIONS = [
    "Why was August slow?",
    "How did July 2026 compare to July 2025?",
    "What were net sales in March 2026 by weekday?",
    "Top 5 items in Q2 2026",
    "Which items sold the most units last 90 days?",
    "Any unusual days in 2026?",
    "Why were refunds high in May 2026?",
    "Average ticket by daypart in June 2026",
    "How many transactions per month in 2025?",
    "Tips by hour in July 2026",
    "Sales by category for here vs to go",
    "net sales trend",
]


@pytest.mark.parametrize("q", QUESTIONS)
def test_analyst_rule_based(metrics, q):
    from services.analyst.rule_based import answer_rule_based
    from utils.dates import Period
    default = Period(LAST_90[0], LAST_90[1], "the last 90 days")
    a = answer_rule_based(q, metrics, default, date(2024, 9, 1), DATA_MAX, window=7)
    assert a.calls, "every answer must show the approved calls it made"
    assert_snapshot(f"analyst_{QUESTIONS.index(q):02d}", {"question": q, "answer": a})
