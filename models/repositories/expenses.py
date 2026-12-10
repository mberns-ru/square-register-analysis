"""core.expenses (the app saves the whole book at once through core.replace_expenses)."""

from __future__ import annotations

from models import db
from models.schemas import ExpenseRow

COLUMNS = "expense_id, incurred_on, ends_on, frequency, category, vendor, description, amount, status, document_path"


def fetch(client, business_id: str) -> list[dict]:
    return db.fetch_all(lambda: db.table(client, "core.expenses").select(COLUMNS).eq("business_id", business_id),
                        order=["incurred_on", "expense_id"])


def replace(client, business_id: str, rows: list[ExpenseRow]) -> int:
    """Replace the business's expenses with `rows` in one transaction. Returns how many were saved."""
    payload = [{k: v for k, v in r.to_db().items() if k != "business_id"} for r in rows]
    return db.rpc(client, "core.replace_expenses", {"p_business": business_id, "p_rows": payload})
