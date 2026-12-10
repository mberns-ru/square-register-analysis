"""core.line_items."""

from __future__ import annotations

from models import db

COLUMNS = ("line_item_id, transaction_id, sold_at, event_type, item_name, category, price_point, quantity, gross_sales, "
           "discounts, net_sales, tax, dining_option")


def fetch(client, business_id: str) -> list[dict]:
    """All of a business's line items, in the order they were saved."""
    return db.fetch_all(lambda: db.table(client, "core.line_items").select(COLUMNS).eq("business_id", business_id),
                        order=["line_item_id"])
