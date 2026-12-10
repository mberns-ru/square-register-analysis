"""Each sale is stored once per business, however exports overlap (20261213000000_items_stored_once.sql), and an
upload is visible to the right people in the organisation. Calls core.ingest_upload() directly, as PostgREST would."""

from __future__ import annotations

import json

from tests.db.conftest import acting_as, new_user
from tests.db.test_no_raw_copies import ITEM_MONEY, TX_MONEY


def _upload(c, bid, kind, start, end, rows):
    raw = [{"row": r["row_number"]} for r in rows]
    return c.execute("select core.ingest_upload(%s, %s, %s, %s, %s, %s, '[]', %s)",
                     (bid, kind, f"{kind}-{start}-{end}.csv", start, end, json.dumps(raw),
                      json.dumps(rows))).fetchone()[0]


def _tx(n, day):
    return {**dict.fromkeys(TX_MONEY, 0), "row_number": n, "transaction_id": f"T{n}", "event_type": "Payment",
            "status": "Complete", "sold_local": f"{day} 09:00", "gross_sales": 5, "net_sales": 5}


def _item(n, txn, day, name="Latte"):
    return {**dict.fromkeys(ITEM_MONEY, 0), "row_number": n, "transaction_id": txn, "item_name": name,
            "event_type": "Payment", "sold_local": f"{day} 09:00", "quantity": 1, "net_sales": 5}


def _counts(db, bid):
    return (db.execute("select count(*) from core.transactions where business_id = %s", (bid,)).fetchone()[0],
            db.execute("select count(*) from core.line_items where business_id = %s", (bid,)).fetchone()[0])


def test_overlapping_exports_store_each_sale_once(db):
    uid = new_user(db)
    bid = db.execute("select business_id from public.business_members where user_id = %s", (uid,)).fetchone()[0]
    july_tx = [_tx(1, "2026-07-03"), _tx(2, "2026-07-20")]
    aug_tx = [_tx(3, "2026-08-05")]
    with acting_as(db, uid) as c:
        _upload(c, bid, "transactions", "2026-07-01", "2026-08-01", july_tx)
        _upload(c, bid, "items", "2026-07-01", "2026-08-01",
                [_item(1, "T1", "2026-07-03"), _item(2, "T1", "2026-07-03", "Scone"), _item(3, "T2", "2026-07-20")])
        # A quarterly export overlapping July: the same July sales again, plus August
        _upload(c, bid, "transactions", "2026-07-01", "2026-10-01", july_tx + aug_tx)
        _upload(c, bid, "items", "2026-07-01", "2026-10-01",
                [_item(1, "T1", "2026-07-03"), _item(2, "T1", "2026-07-03", "Scone"), _item(3, "T2", "2026-07-20"),
                 _item(4, "T3", "2026-08-05")])
        # The same July file once more, as people do
        _upload(c, bid, "items", "2026-07-01", "2026-08-01",
                [_item(1, "T1", "2026-07-03"), _item(2, "T1", "2026-07-03", "Scone"), _item(3, "T2", "2026-07-20")])
    assert _counts(db, bid) == (3, 4)  # 3 sales, 4 items: nothing counted twice


def test_an_upload_reaches_the_right_people_in_the_organisation(db):
    owner = new_user(db, "Olive", "Downtown")
    bid = db.execute("select business_id from public.business_members where user_id = %s", (owner,)).fetchone()[0]
    org = db.execute("select org_id from public.businesses where business_id = %s", (bid,)).fetchone()[0]
    viewer, admin, member, outsider = (new_user(db, n, None) for n in ("Vi", "Ada", "Mem", "Out"))
    db.execute("insert into public.business_members (business_id, user_id, role) values (%s, %s, 'viewer')",
               (bid, viewer))
    db.execute("insert into public.org_members (org_id, user_id, role) values (%s, %s, 'admin'), (%s, %s, 'member')",
               (org, admin, org, member))
    with acting_as(db, viewer) as c:  # anyone at the location may upload
        _upload(c, bid, "transactions", "2026-07-01", "2026-08-01", [_tx(1, "2026-07-03")])
    seen = {}
    for who, uid in {"owner": owner, "viewer": viewer, "org admin": admin, "org member, not at this location": member,
                     "outsider": outsider}.items():
        with acting_as(db, uid) as c:
            seen[who] = c.execute("select count(*) from core.transactions where business_id = %s",
                                  (bid,)).fetchone()[0]
    assert seen == {"owner": 1, "viewer": 1, "org admin": 1, "org member, not at this location": 0, "outsider": 0}
    assert _counts(db, bid) == (1, 0)  # stored once, for the business, not per person
