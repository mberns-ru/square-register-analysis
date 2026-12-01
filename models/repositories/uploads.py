"""Saving uploads (core.ingest_upload) and reading the upload history (core.upload_history)."""

from __future__ import annotations

from datetime import date

from models import db


def ingest(client, business_id: str, kind: str, file_name: str, period_start: date | None, period_end: date | None,
           raw: list[dict], rejected: list[dict], rows: list[dict]) -> dict:
    """Save one export file in a single transaction. Returns {batch_id, saved, removed, replaced_uploads,
    linked_refunds, rejected}. Re-saving the same period replaces the earlier upload."""
    return db.rpc(client, "core.ingest_upload", {
        "p_business": business_id, "p_kind": kind, "p_file_name": file_name,
        "p_period_start": period_start.isoformat() if period_start else None,
        "p_period_end": period_end.isoformat() if period_end else None,
        "p_raw": raw, "p_rejected": rejected, "p_rows": rows})


def history(client, business_id: str) -> list[dict]:
    return db.fetch_all(lambda: db.table(client, "core.upload_history").select("*").eq("business_id", business_id),
                        order=["uploaded_at", "batch_id"])
