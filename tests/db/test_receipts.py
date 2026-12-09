"""Receipt files with their expenses: the service, the direct path and the API (Storage itself is an in-memory
stand-in here; its access rules are checked in SQL in test_receipts_policies.py)."""

from __future__ import annotations

import uuid
from datetime import date

import pandas as pd
import pytest

from services import expenses, receipts
from tests.db.conftest import api_client, new_user
from tests.fake_supabase import FakeStorage

PDF = b"%PDF-1.4 receipt"


@pytest.fixture
def shop(committed, postgrest_url):
    uid = new_user(committed, "Kai", f"Receipt Cafe {uuid.uuid4().hex[:6]}")
    bid = str(committed.execute("select business_id from public.business_members where user_id = %s", (uid,)).fetchone()[0])
    client = api_client(postgrest_url, uid)
    client.storage = FakeStorage()
    return {"uid": uid, "bid": bid, "client": client}


def test_store_checks_and_paths(shop):
    c, bid = shop["client"], shop["bid"]
    path = receipts.store(c, bid, "../../Costco receipt #12.pdf", PDF, "application/pdf")
    assert path.startswith(f"{bid}/") and path.endswith("-Costco-receipt-12.pdf") and ".." not in path
    assert receipts.view_url(c, bid, path).startswith("https://storage.test/receipts/")
    for name, data, kind, msg in [("x.exe", b"MZ", "application/octet-stream", "PNG, JPEG"),
                                  ("big.pdf", b"x" * (10 * 1024 * 1024 + 1), "application/pdf", "limited to 10 MB"),
                                  ("e.pdf", b"", "application/pdf", "empty")]:
        with pytest.raises(receipts.ReceiptError, match=msg):
            receipts.store(c, bid, name, data, kind)
    with pytest.raises(receipts.ReceiptError, match="doesn't belong"):
        receipts.view_url(c, bid, f"{uuid.uuid4()}/someone-else.pdf")


def test_document_backed_expense_keeps_its_receipt(shop):
    c, bid = shop["client"], shop["bid"]
    path = receipts.store(c, bid, "cups.pdf", PDF, "application/pdf")
    rows = expenses.post_draft(expenses.draft_lines([{"Item": "Cups", "Qty": 3, "Unit price": 24, "Category": "Supplies"}]),
                               "Costco", date(2026, 8, 15), "Document-backed", None, estimated=False,
                               document="cups.pdf", receipt_path=path)
    book = pd.concat([expenses.sample_book(date(2026, 1, 1)), pd.DataFrame(rows)], ignore_index=True)
    expenses.save_book(c, bid, book)
    back = expenses.load_book(c, bid)
    cups = back[back["Receipt"].notna()].iloc[0]
    assert (cups["Status"], cups["Receipt"]) == ("Document-backed", path)
    assert back["Receipt"].isna().sum() == 6  # the sample rows have none
    # Dropping the expense from the book deletes its file; other businesses' files are never touched
    other = f"{uuid.uuid4()}/not-mine.pdf"
    c.storage.files[("receipts", other)] = (PDF, "application/pdf")
    expenses.save_book(c, bid, back[back["Receipt"].isna()])
    assert ("receipts", path) not in c.storage.files and ("receipts", other) in c.storage.files


def test_without_a_stored_file_document_backed_is_saved_as_confirmed(shop):
    c, bid = shop["client"], shop["bid"]
    book = pd.DataFrame([{"Category": "Supplies", "Description": "Lids", "Vendor": "", "Amount": 9.0,
                          "Frequency": "One-time", "Start Date": date(2026, 8, 1), "End Date": None,
                          "Status": "Document-backed", "Receipt": None}])
    expenses.save_book(c, bid, book)
    assert expenses.load_book(c, bid).iloc[0]["Status"] == "Confirmed"


def test_receipts_over_the_api(api, committed):
    from tests.db.test_api_db import bearer
    owner = new_user(committed, "Ola", f"Api Receipts {uuid.uuid4().hex[:6]}")
    bid = str(committed.execute("select business_id from public.business_members where user_id = %s", (owner,)).fetchone()[0])
    viewer = new_user(committed, "Vi", None)
    committed.execute("insert into public.business_members values (%s, %s, 'viewer')", (bid, viewer))
    base = f"/api/businesses/{bid}/expenses"
    up = api.client.post(f"{base}/receipts", headers=bearer(owner), files={"file": ("r.pdf", PDF, "application/pdf")})
    assert up.status_code == 200, up.text
    path = up.json()["path"]
    assert api.client.post(f"{base}/receipts", headers=bearer(viewer),
                           files={"file": ("r.pdf", PDF, "application/pdf")}).status_code == 403
    assert api.client.post(f"{base}/receipts", headers=bearer(owner),
                           files={"file": ("r.txt", b"hi", "text/plain")}).status_code == 400
    link = api.client.get(f"{base}/receipts/url", headers=bearer(viewer), params={"path": path})
    assert link.status_code == 200 and path in link.json()["url"]
    assert api.client.get(f"{base}/receipts/url", headers=bearer(viewer),
                          params={"path": f"{uuid.uuid4()}/x.pdf"}).status_code == 404
    row = {"category": "Supplies", "description": "Cups", "amount": 72, "start_date": "2026-08-15",
           "status": "Document-backed", "receipt": path}
    saved = api.client.put(base, headers=bearer(owner), json=[row]).json()
    assert saved[0]["status"] == "Document-backed" and saved[0]["receipt"] == path


def test_posting_a_receipt_draft_in_the_app(api_mode, committed):
    """API mode: a draft that came with a receipt stores the file and posts the expense as Document-backed."""
    from streamlit.testing.v1 import AppTest

    from tests.db.test_api_mode import PASSWORD, ROOT, _api_page, _ok
    from tests.db.test_app_db import register
    email = f"rc-{uuid.uuid4().hex[:6]}@example.com"
    uid = new_user(committed, "Rae", f"Draft Cafe {email[3:9]}", email=email)
    register(api_mode.backend, uid, email, "Rae")
    at = AppTest.from_function(_api_page, args=("expenses", email, PASSWORD, str(ROOT)), default_timeout=120)
    at.session_state["exp_queue"] = [{
        "id": 1, "editing": False,
        "vendor": "Costco", "date": pd.Timestamp("2026-08-15"), "stated_total": 72.0, "text": "",
        "lines": expenses.draft_lines([{"Item": "Cups", "Qty": 3, "Unit price": 24, "Category": "Supplies"}]),
        "doc": "costco.pdf", "doc_bytes": PDF, "doc_type": "application/pdf"}]
    at.session_state["exp_chat"] = []
    _ok(at.run())
    at.button(key="dr_yes_1").click().run()  # "Yes, add $72.00"
    _ok(at)
    book = at.session_state["expenses"]
    row = book[book["Receipt"].notna()].iloc[0]
    assert row["Status"] == "Document-backed" and row["Receipt"] in {p for _, p in api_mode.storage.files}
    assert row["Description"].endswith("(receipt: costco.pdf)")
