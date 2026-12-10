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


def latest_stamp(client, business_id: str) -> str | None:
    """A short fingerprint of the business's newest upload (time and batch), or None when there are none. Any
    upload, re-upload or replacement changes it, so a session can tell its data is out of date with one tiny read."""
    rows = (db.table(client, "core.upload_history").select("uploaded_at, batch_id").eq("business_id", business_id)
            .order("uploaded_at", desc=True).limit(1).execute().data) or []
    return f"{rows[0]['uploaded_at']}|{rows[0]['batch_id']}" if rows else None
