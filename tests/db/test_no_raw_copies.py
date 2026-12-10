"""Uploads keep only the cleaned rows: no raw copy of every row (20261212000000_stop_raw_copies.sql). The row count
and rejected rows (with the rows as received) are still recorded. Calls core.ingest_upload() directly as the owner,
so it runs without PostgREST."""

from __future__ import annotations

import json

from tests.db.conftest import acting_as, new_user


def _ingest(c, bid, kind, raw, rejected, rows):
    return c.execute("select core.ingest_upload(%s, %s, %s, '2026-07-01', '2026-07-31', %s, %s, %s)",
                     (bid, kind, f"{kind}-2026-07.csv", json.dumps(raw), json.dumps(rejected),
                      json.dumps(rows))).fetchone()[0]


# The app sends every column (explicit nulls aren't replaced by column defaults); zeros where nothing is set.
TX_MONEY = ["gross_sales", "discounts", "service_charges", "net_sales", "gift_card_sales", "tax", "tip",
            "partial_refunds", "total_collected", "fees", "net_total", "card_amount", "cash_amount",
            "gift_card_amount", "other_tender_amount"]
ITEM_MONEY = ["quantity", "gross_sales", "discounts", "net_sales", "tax"]


def test_upload_saves_cleaned_rows_only(db):
    uid = new_user(db)
    bid = db.execute("select business_id from public.business_members where user_id = %s", (uid,)).fetchone()[0]
    tx_raw = [{"Transaction ID": "T1", "Net Sales": "$5.00"}, {"Transaction ID": "", "Net Sales": "oops"}]
    tx_rows = [{**dict.fromkeys(TX_MONEY, 0), "row_number": 1, "transaction_id": "T1", "event_type": "Payment",
                "status": "Complete", "sold_local": "2026-07-01 09:00", "gross_sales": 5, "net_sales": 5}]
    it_raw = [{"Transaction ID": "T1", "Item": "Latte"}, {"Transaction ID": "T9", "Item": "Scone"}]
    item = {**dict.fromkeys(ITEM_MONEY, 0), "event_type": "Payment", "sold_local": "2026-07-01 09:00", "quantity": 1}
    it_rows = [{**item, "row_number": 1, "transaction_id": "T1", "item_name": "Latte", "net_sales": 5},
               {**item, "row_number": 2, "transaction_id": "T9", "item_name": "Scone", "net_sales": 3}]

    with acting_as(db, uid) as c:
        tx = _ingest(c, bid, "transactions", tx_raw, [{"row_number": 2, "reason": "Bad date", "data": tx_raw[1]}],
                     tx_rows)
        it = _ingest(c, bid, "items", it_raw, [], it_rows)
    assert (tx["saved"], tx["rejected"]) == (1, 1)
    assert (it["saved"], it["rejected"]) == (1, 1)  # the scone's transaction isn't loaded

    assert db.execute("select count(*) from raw.transaction_rows").fetchone()[0] == 0
    assert db.execute("select count(*) from raw.item_rows").fetchone()[0] == 0
    assert db.execute("select count(*) from core.transactions where business_id = %s", (bid,)).fetchone()[0] == 1
    assert db.execute("select count(*) from core.line_items where business_id = %s", (bid,)).fetchone()[0] == 1

    counts = dict(db.execute("select kind, row_count from raw.upload_batches where business_id = %s",
                             (bid,)).fetchall())
    assert counts == {"transactions": 2, "items": 2}
    rejected = db.execute("""select r.reason, r.data from raw.rejected_rows r
                             join raw.upload_batches b using (batch_id)
                             where b.business_id = %s order by b.kind""", (bid,)).fetchall()
    assert [d for _, d in rejected] == [it_raw[1], tx_raw[1]]  # rows as received, for the Data page
