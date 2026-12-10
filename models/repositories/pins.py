"""core.pinned_insights: AI Analyst answers pinned to a page of a location (shared with everyone who can see it).
Row-level security decides who reads, pins and unpins (migration 20261210000000_pinned_insights.sql)."""

from __future__ import annotations

import json

import pandas as pd

from models import db

MAX_ROWS = 200  # per pinned table: answers are small; this keeps a pin small whatever is asked


def table_to_json(title: str, df: pd.DataFrame) -> dict:
    """{title, columns, rows} with JSON-safe values (dates as ISO text, missing as null)."""
    part = df.head(MAX_ROWS).copy()
    part.columns = [str(c) for c in part.columns]
    for c in part.columns:  # categories (e.g. dayparts) as plain text
        if isinstance(part[c].dtype, pd.CategoricalDtype):
            part[c] = part[c].astype(str)
    split = json.loads(part.to_json(orient="split", date_format="iso", index=False))
    return {"title": title, "columns": split["columns"], "rows": split["data"]}


def table_from_json(t: dict) -> tuple[str, pd.DataFrame]:
    return t.get("title", ""), pd.DataFrame(t.get("rows", []), columns=t.get("columns", []))


def for_business(client, business_id: str) -> list[dict]:
    """Every pin of the business, oldest first: [{pin_id, page, question, answer_text, bars, tables, created_by,
    created_at}] with tables as [(title, DataFrame)]."""
    rows = (db.table(client, "core.pinned_insights")
            .select("pin_id, page, question, answer_text, bars, tables, created_by, created_at")
            .eq("business_id", business_id).order("created_at").execute().data) or []
    for r in rows:
        r["pin_id"] = str(r["pin_id"])
        r["bars"] = [tuple(b) for b in r.get("bars") or []]
        r["tables"] = [table_from_json(t) for t in r.get("tables") or []]
    return rows


def add(client, business_id: str, page: str, question: str, answer_text: str, bars: list,
        tables_json: list[dict]) -> None:
    """tables_json: [table_to_json(...)]."""
    db.table(client, "core.pinned_insights").insert({
        "business_id": business_id, "page": page, "question": question[:1000], "answer_text": answer_text[:20000],
        "bars": [[str(k), float(v)] for k, v in (bars or [])], "tables": tables_json,
    }).execute()


def remove(client, pin_id: str) -> int:
    """Rows deleted (0 when row-level security doesn't let the caller remove it)."""
    r = db.table(client, "core.pinned_insights").delete().eq("pin_id", pin_id).execute()
    return len(r.data or [])
