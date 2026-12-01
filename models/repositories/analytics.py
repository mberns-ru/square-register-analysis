"""Read-only analytics views (computed in the database)."""

from __future__ import annotations

from models import db


def daily_sales(client, business_id: str) -> list[dict]:
    return db.fetch_all(lambda: db.table(client, "analytics.daily_sales").select("*").eq("business_id", business_id),
                        order=["day"])


def monthly_pnl(client, business_id: str) -> list[dict]:
    return db.fetch_all(lambda: db.table(client, "analytics.monthly_pnl").select("*").eq("business_id", business_id),
                        order=["month"])
