"""public.businesses and public.business_members."""

from __future__ import annotations

from models import db


def access(client) -> list[dict]:
    """What the caller may do at each location they can read (core.my_access): [{business_id, business_name,
    org_id, org_name, org_role, role, permissions}]. role is null for an app admin's read-only view."""
    return db.rpc(client, "core.my_access", {}) or []


def create(client, name: str, created_by: str, org_id: str | None = None) -> None:
    """A new business (location); database triggers make created_by its owner and, without org_id, give it an
    organisation of its own."""
    row = {"name": name, "created_by": created_by} | ({"org_id": org_id} if org_id else {})
    db.table(client, "businesses").insert(row).execute()


def timezone(client, business_id: str) -> str:
    rows = db.table(client, "businesses").select("timezone").eq("business_id", business_id).execute().data
    if not rows:
        raise LookupError("business not found")
    return rows[0]["timezone"]
