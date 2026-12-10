"""models/db.py (client safety and per-user scoping), models/schemas.py (validation and conversions), and
utils/logging.py. No database needed: outgoing HTTP requests are captured instead of sent."""

from __future__ import annotations

import base64
import json
import logging
from datetime import date
from uuid import uuid4

import httpx
import pandas as pd
import pytest
from pydantic import ValidationError

from models import db
from models import schemas as S

URL, KEY = "https://abc.supabase.co", "sb_publishable_test"


def jwt(payload: dict) -> str:
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{enc({'alg': 'HS256'})}.{enc(payload)}.signature"


# db -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("key", ["sb_secret_abc123", jwt({"role": "service_role", "iss": "supabase"})])
def test_secret_keys_are_refused(key):
    with pytest.raises(db.UnsafeKeyError):
        db.make_client(URL, key)


def test_auth_service_refuses_secret_keys_too():
    from services import auth
    with pytest.raises(db.UnsafeKeyError):
        auth.make_client(URL, "sb_secret_abc123")


@pytest.mark.parametrize("key", [KEY, jwt({"role": "anon", "iss": "supabase"}), "not-a-jwt"])
def test_publishable_keys_are_accepted(key):
    db.assert_publishable(key)


@pytest.fixture
def captured(monkeypatch):
    sent = []

    def fake_send(self, request, **kw):
        sent.append(request)
        return httpx.Response(200, json=[], request=request)
    monkeypatch.setattr(httpx.Client, "send", fake_send)
    return sent


def test_user_client_sends_the_users_token_on_every_query(captured):
    c = db.for_user(URL, KEY, "user-access-token")
    db.table(c, "core.transactions").select("transaction_id").eq("business_id", "b1").execute()
    db.table(c, "analytics.daily_sales").select("*").execute()
    db.table(c, "businesses").select("name").execute()
    assert [(r.url.path, r.headers["accept-profile"]) for r in captured] == [
        ("/rest/v1/transactions", "core"), ("/rest/v1/daily_sales", "analytics"), ("/rest/v1/businesses", "public")]
    assert {r.headers["authorization"] for r in captured} == {"Bearer user-access-token"}
    assert {r.headers["apikey"] for r in captured} == {KEY}
    assert all("supabase-py" in r.headers["x-client-info"] for r in captured)  # defaults kept


def test_signed_out_client_uses_only_the_publishable_key(captured):
    db.table(db.make_client(URL, KEY), "businesses").select("name").execute()
    assert captured[0].headers["authorization"] == f"Bearer {KEY}"


def test_clients_do_not_share_tokens(captured):
    a, b = db.for_user(URL, KEY, "token-a"), db.for_user(URL, KEY, "token-b")
    db.table(a, "businesses").select("*").execute()
    db.table(b, "businesses").select("*").execute()
    db.table(db.make_client(URL, KEY), "businesses").select("*").execute()
    assert [r.headers["authorization"] for r in captured] == ["Bearer token-a", "Bearer token-b", f"Bearer {KEY}"]


def test_no_deprecated_client_options(captured):
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        c = db.for_user(URL, KEY, "t")
        db.table(c, "core.transactions").select("*").execute()
        db.table(c, "businesses").select("*").execute()
    assert c.postgrest.session.timeout.read == db.TIMEOUT_SECONDS


def test_for_user_needs_a_token():
    with pytest.raises(ValueError, match="access token"):
        db.for_user(URL, KEY, "")


@pytest.mark.parametrize("name", ["raw.upload_batches", "private.is_member", "auth.users"])
def test_unexposed_schemas_are_rejected(name):
    with pytest.raises(ValueError, match="isn't exposed"):
        db.table(db.make_client(URL, KEY), name)


# schemas ------------------------------------------------------------------------------------------
BID = uuid4()


def test_expense_row_repeats_the_tables_checks():
    ok = S.ExpenseRow(business_id=BID, incurred_on=date(2026, 7, 1), amount=10)
    assert ok.to_db() == {"business_id": str(BID), "incurred_on": "2026-07-01", "frequency": "One-time",
                          "category": "Other", "amount": 10.0, "status": "Estimated"}
    for bad in [{"amount": -1}, {"ends_on": date(2026, 6, 30)}, {"status": "Document-backed"},
                {"frequency": "Daily"}, {"status": "Maybe"}]:
        with pytest.raises(ValidationError):
            S.ExpenseRow(**{"business_id": BID, "incurred_on": date(2026, 7, 1), "amount": 10, **bad})


def test_expense_row_from_the_expense_book():
    from services.expenses import sample_book
    rows = [S.ExpenseRow.from_book(BID, r) for r in sample_book(date(2025, 1, 1)).to_dict("records")]
    assert [(r.category, r.frequency, r.amount) for r in rows][:2] == [("Rent", "Monthly", 3000.0),
                                                                        ("Payroll", "Weekly", 1700.0)]
    assert rows[0].vendor == "Landlord" and rows[1].vendor is None and rows[0].ends_on is None


def test_transaction_and_member_literals():
    with pytest.raises(ValidationError):
        S.TransactionRow(business_id=BID, transaction_id="T", event_type="Sale", sold_at="2026-07-01T09:00:00")
    with pytest.raises(ValidationError, match="only refunds"):
        S.TransactionRow(business_id=BID, transaction_id="T", event_type="Payment", sold_at="2026-07-01T09:00:00",
                         refunded_payment_id="P1")
    with pytest.raises(ValidationError):
        S.BusinessOut(business_id="b", name="x", role="superuser")
    with pytest.raises(ValidationError):  # unknown fields are typos, not data
        S.UploadBatchRow(business_id=BID, kind="items", file_name="a.csv", rows=3)


def test_api_request_validation():
    assert S.AskRequest(question="  Why was July slow? ").question == "Why was July slow?"
    assert S.AskRequest(question="x", provider="anthropic:claude-sonnet-5-5").provider
    for bad in [{"question": "   "}, {"question": "x" * 501}, {"question": "x", "provider": "claude"}]:
        with pytest.raises(ValidationError):
            S.AskRequest(**bad)
    with pytest.raises(ValidationError):
        S.DateRange(start=date(2026, 7, 2), end=date(2026, 7, 1))


def test_responses_from_service_outputs(dataset, metrics):
    from services import forecast
    from services.analyst.rule_based import answer_rule_based
    from services.auth import Account
    from utils.dates import Period
    a = answer_rule_based("Top 5 items in Q2 2026", metrics, Period(date(2026, 6, 3), date(2026, 8, 31), "x"),
                          date(2024, 9, 1), date(2026, 8, 31), 7)
    out = S.AnswerOut.from_answer(a)
    assert out.tables and out.tables[0].columns[0] == "Item" and json.loads(out.model_dump_json())["calls"]

    fc = S.ForecastOut.from_forecast(forecast.sales_forecast(dataset["daily"], 14))
    assert len(fc.points) == 14 and fc.origin == date(2026, 8, 31) and fc.points[0].day == date(2026, 9, 1)
    assert all(p.low <= p.sales <= p.high for p in fc.points) and fc.mape is not None

    rep = S.LoadReportOut.from_report(dataset["tx_report"])
    assert rep.bad_dates == 1 and rep.extra["Duplicate files skipped"] == 1

    acct = Account("u1", "o@example.com", "Robin", [{"business_id": "b1", "name": "Elm", "role": "owner"}])
    assert S.AccountOut.from_account(acct).businesses[0].role == "owner"


def test_table_out_cleans_missing_values():
    t = S.TableOut.from_frame("t", pd.DataFrame({"a": [1.5, float("nan")], "d": [pd.Timestamp("2026-07-01"), pd.NaT]}))
    assert t.rows == [[1.5, "2026-07-01T00:00:00"], [None, None]]
    json.dumps(t.model_dump())


# logging ------------------------------------------------------------------------------------------
def test_logging_configures_once(capsys):
    from utils.logging import configure, get_logger
    root = configure("WARNING")
    configure("DEBUG")
    assert len([h for h in root.handlers if getattr(h, "_databased", False)]) == 1 and root.level == logging.DEBUG
    get_logger("tests").info("hello from tests")
    assert "databased.tests: hello from tests" in capsys.readouterr().err
    configure("WARNING")


class _Pages:
    """A fake select builder over `n` rows that records which ranges were asked for."""

    def __init__(self, n, log):
        self.n, self.log, self.lo, self.hi = n, log, 0, 0

    def order(self, _col):
        return self

    def range(self, lo, hi):
        self.lo, self.hi = lo, hi
        return self

    def execute(self):
        self.log.append(self.lo)
        return type("R", (), {"data": [{"i": i} for i in range(self.lo, min(self.hi + 1, self.n))]})()


@pytest.mark.parametrize("n", [0, 1, 999, 1000, 1001, 6000, 6999, 7000, 13500])
@pytest.mark.parametrize("parallel", [1, 6])
def test_fetch_all_returns_every_row_in_order(n, parallel):
    log = []
    rows = db.fetch_all(lambda: _Pages(n, log), order=["i"], page_size=1000, parallel=parallel)
    assert [r["i"] for r in rows] == list(range(n))
    assert len(log) <= n // 1000 + 1 + (parallel - 1)  # at most one batch of extra (empty) requests
