"""core.transactions."""

from __future__ import annotations

from models import db

COLUMNS = ("transaction_id, payment_id, event_type, status, sold_at, gross_sales, discounts, service_charges, "
           "net_sales, gift_card_sales, tax, tip, partial_refunds, total_collected, fees, net_total, card_amount, "
           "cash_amount, gift_card_amount, other_tender_amount, source, channel, location, dining_option, "
           "refund_reason, customer_id, deposit_id, staff_id")


def fetch(client, business_id: str, status: str | None = "Complete") -> list[dict]:
    """All of a business's transactions (only Complete ones by default), oldest first."""
    def q():
        b = db.table(client, "core.transactions").select(COLUMNS).eq("business_id", business_id)
        return b.eq("status", status) if status else b
    return db.fetch_all(q, order=["sold_at", "transaction_id"])


def count(client, business_id: str, status: str) -> int:
    r = (db.table(client, "core.transactions").select("transaction_id", count="exact", head=True)
         .eq("business_id", business_id).eq("status", status).execute())
    return r.count or 0
