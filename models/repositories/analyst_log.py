"""core.analyst_questions: every question asked of the AI analyst."""

from __future__ import annotations

from models import db
from models.schemas import AnalystQuestionRow


def add(client, row: AnalystQuestionRow) -> None:
    """Log a question (asked_by and asked_at are filled in by the database)."""
    db.table(client, "core.analyst_questions").insert(row.to_db(), returning="minimal").execute()


def recent(client, business_id: str, limit: int = 50) -> list[dict]:
    return (db.table(client, "core.analyst_questions").select("asked_at, question, engine, calls")
            .eq("business_id", business_id).order("asked_at", desc=True).limit(limit).execute().data) or []
