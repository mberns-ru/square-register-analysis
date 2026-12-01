"""public.businesses and public.business_members."""

from __future__ import annotations

from models import db


def memberships(client, user_id: str) -> list[dict]:
    """[{business_id, name, role}] for every business the user belongs to."""
    rows = (db.table(client, "business_members").select("role, businesses(business_id, name)")
            .eq("user_id", user_id).execute().data) or []
    return [{"business_id": r["businesses"]["business_id"], "name": r["businesses"]["name"], "role": r["role"]}
            for r in rows if r.get("businesses")]


def create(client, name: str, created_by: str) -> None:
    """A new business; a database trigger makes created_by its owner."""
    db.table(client, "businesses").insert({"name": name, "created_by": created_by}).execute()


def timezone(client, business_id: str) -> str:
    rows = db.table(client, "businesses").select("timezone").eq("business_id", business_id).execute().data
    if not rows:
        raise LookupError("business not found")
    return rows[0]["timezone"]


def all_businesses(client) -> list[dict]:
    """Every business the caller can read ({business_id, name}); for an admin, all of them."""
    return db.table(client, "businesses").select("business_id, name").order("name").execute().data or []
