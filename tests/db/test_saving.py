"""Saving through the Data API: who may save, replacing a month, rejected rows, expenses and the question log."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from services import dataset, expenses
from tests.conftest import sources
from tests.db.conftest import api_client, new_user


def _business(conn, uid):
    return str(conn.execute("select business_id from public.business_members where user_id = %s and role = 'owner'",
                            (uid,)).fetchone()[0])


@pytest.fixture
def cafe(postgrest_url, committed):
    owner = new_user(committed, "Robin", "Saving Cafe")
    bid = _business(committed, owner)
    return {"owner": owner, "bid": bid, "client": api_client(postgrest_url, owner), "url": postgrest_url}


def _month(data_dir, kind, month="2026-07"):
    return next((n, p) for n, p in sources(data_dir, kind) if f"-{month}-01-" in n)


def test_viewer_can_upload_and_outsider_cannot_read(cafe, committed, data_dir):
    viewer = new_user(committed, "Vi", None)  # everyone at a location may upload sales data
    committed.execute("insert into public.business_members (business_id, user_id, role) values (%s, %s, 'viewer')",
                      (cafe["bid"], viewer))
    res = dataset.save_upload(api_client(cafe["url"], viewer), cafe["bid"], *_month(data_dir, "transactions"),
                              "transactions")
    assert res.error is None and res.saved > 0
    outsider = new_user(committed, "Out", "Other Cafe")
    with pytest.raises(LookupError):
        dataset.load_business_dataset(api_client(cafe["url"], outsider), cafe["bid"])


def test_items_need_their_transactions_first(cafe, data_dir):
    res = dataset.save_upload(cafe["client"], cafe["bid"], *_month(data_dir, "items"), "items")
    assert res.error is None and res.saved == 0 and res.rejected > 1000
    ds = dataset.load_business_dataset(cafe["client"], cafe["bid"])
    assert ds["items"].empty and "Transaction not loaded (upload that month's transactions export first)" in \
        ds["items_report"].extra
    # Uploading the transactions and then the items again fixes it (the second items upload replaces the first)
    assert dataset.save_upload(cafe["client"], cafe["bid"], *_month(data_dir, "transactions"), "transactions").saved
    again = dataset.save_upload(cafe["client"], cafe["bid"], *_month(data_dir, "items"), "items")
    assert again.replaced and again.rejected == 0 and again.saved > 1000


def test_reuploading_an_edited_month_replaces_it(cafe, data_dir):
    name, path = _month(data_dir, "transactions")
    first = dataset.save_upload(cafe["client"], cafe["bid"], name, path, "transactions")
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    edited = df.iloc[10:].copy()  # 10 sales disappeared from the re-export
    edited.loc[edited.index[0], "Net Sales"] = "$999.00"
    second = dataset.save_upload(cafe["client"], cafe["bid"], name, edited.to_csv(index=False).encode(), "transactions")
    assert second.replaced and second.saved == first.saved - 10
    tx = dataset.load_business_dataset(cafe["client"], cafe["bid"])["tx"]
    assert len(tx) == len(edited[edited["Transaction Status"] != "Voided"])
    assert 999.0 in tx["Net Sales"].tolist()


def test_unsupported_event_types_are_rejected(cafe, data_dir):
    name, path = _month(data_dir, "transactions")
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    df.loc[df.index[:3], "Event Type"] = "Chargeback"
    res = dataset.save_upload(cafe["client"], cafe["bid"], name, df.to_csv(index=False).encode(), "transactions")
    assert res.rejected == 3
    assert dataset.load_business_dataset(cafe["client"], cafe["bid"])["tx_report"].extra["Unsupported event type"] == 3


def test_not_a_square_export(cafe):
    res = dataset.save_upload(cafe["client"], cafe["bid"], "notes.csv", b"a,b\n1,2\n", "transactions")
    assert "doesn't look like a Square" in res.error


def test_expense_book_round_trip(cafe):
    book = expenses.sample_book(date(2025, 1, 1))
    receipt = expenses.post_draft(expenses.draft_lines([{"Item": "Cups", "Qty": 3, "Unit price": 24,
                                                         "Category": "Supplies"}]),
                                  "Costco", date(2026, 8, 15), "Document-backed", None, estimated=False,
                                  document="costco.pdf")
    typing = {"Category": "Rent", "Description": "", "Vendor": "", "Amount": None, "Frequency": None,
              "Start Date": None, "End Date": None, "Status": "Estimated"}  # a half-typed editor row
    book = pd.concat([book, pd.DataFrame(receipt), pd.DataFrame([typing])], ignore_index=True)
    assert expenses.save_book(cafe["client"], cafe["bid"], book) == len(book) - 1
    back = expenses.load_book(cafe["client"], cafe["bid"])
    assert list(back.columns) == expenses.COLUMNS and len(back) == len(book) - 1
    cups = back[back["Description"].str.contains("receipt: costco.pdf", regex=False)].iloc[0]
    assert (cups["Status"], cups["Amount"], cups["Description"]) == ("Confirmed", 72.0, "Cups ×3 @ $24.00 (receipt: costco.pdf)")
    assert back["Amount"].sum() == pytest.approx(book["Amount"].sum())
    assert expenses.save_book(cafe["client"], cafe["bid"], expenses.empty_book()) == 0  # clearing works too
    assert expenses.load_book(cafe["client"], cafe["bid"]).empty


def test_questions_are_logged(cafe, committed):
    from models.repositories import analyst_log
    from services.analyst.answer import Answer
    from services.analyst.service import log_question
    viewer = new_user(committed, "Vi", None)
    committed.execute("insert into public.business_members (business_id, user_id, role) values (%s, %s, 'viewer')",
                      (cafe["bid"], viewer))
    log_question(api_client(cafe["url"], viewer), cafe["bid"], "How was July?",
                 Answer("Fine.", ["metric_total(metric=net_sales)"], range_note="2026-07-01 to 2026-07-31"))
    rows = analyst_log.recent(cafe["client"], cafe["bid"])
    assert [(r["question"], r["engine"], r["calls"]) for r in rows] == [
        ("How was July?", "rule-based", ["metric_total(metric=net_sales)"])]
    who = committed.execute("select asked_by::text from core.analyst_questions where business_id = %s",
                            (cafe["bid"],)).fetchone()[0]
    assert who == viewer


def test_database_daily_sales_agree_with_pandas(cafe, data_dir):
    """Two implementations of the same numbers: the SQL view analytics.daily_sales and services' daily_table."""
    from models.repositories import analytics
    for kind in ("transactions",):
        dataset.save_uploads(cafe["client"], cafe["bid"], [_month(data_dir, kind, m) for m in ("2026-06", "2026-07")], [])
    sql = pd.DataFrame(analytics.daily_sales(cafe["client"], cafe["bid"])).set_index("day")
    py = dataset.load_business_dataset(cafe["client"], cafe["bid"])["daily"]
    py = py[py["Transactions"] > 0]
    sql.index = pd.to_datetime(sql.index)
    assert list(sql.index) == list(py.index)
    for s_col, p_col in [("net_sales", "Net Sales"), ("refunds", "Refunds"), ("tips", "Tips"),
                         ("processing_fees", "Processing Fees"), ("transactions", "Transactions")]:
        assert sql[s_col].astype(float).round(2).tolist() == pytest.approx(py[p_col].round(2).tolist()), s_col


def test_upload_results_say_why_rows_were_skipped(cafe, data_dir):
    """Items whose sale isn't uploaded are set aside by the database; the result says so, with a count."""
    res = dataset.save_upload(cafe["client"], cafe["bid"], *_month(data_dir, "items"), "items")
    assert res.rejected > 0 and sum(res.reasons.values()) == res.rejected
    assert res.reasons.get(dataset.NO_SALE_YET) == res.rejected
