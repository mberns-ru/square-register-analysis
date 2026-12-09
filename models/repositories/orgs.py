"""Organisations and people's access (public.organisations, public.org_members, public.business_members and the
core.* organisation functions). Every call runs as the signed-in user; the database decides what's allowed."""

from __future__ import annotations

from models import db


def mine(client) -> list[dict]:
    """[{org_id, name, my_role, locations}]"""
    return db.rpc(client, "core.my_organisations", {}) or []


def people(client, org_id: str) -> list[dict]:
    """[{user_id, email, full_name, org_role, locations: [{business_id, name, role, permissions}], joined_at}]"""
    return db.rpc(client, "core.org_people", {"p_org": org_id}) or []


def add_by_email(client, org_id: str, email: str, role: str) -> str:
    return db.rpc(client, "core.org_add_member", {"p_org": org_id, "p_email": email, "p_role": role})


def set_role(client, org_id: str, user_id: str, role: str) -> int:
    r = db.table(client, "org_members").update({"role": role}).eq("org_id", org_id).eq("user_id", user_id).execute()
    return len(r.data or [])


def remove(client, org_id: str, user_id: str) -> int:
    r = db.table(client, "org_members").delete().eq("org_id", org_id).eq("user_id", user_id).execute()
    return len(r.data or [])


def rename(client, org_id: str, name: str) -> int:
    r = db.table(client, "organisations").update({"name": name}).eq("org_id", org_id).execute()
    return len(r.data or [])


def add_to_location(client, business_id: str, user_id: str, role: str, permissions: list[str] | None) -> None:
    row = {"business_id": business_id, "user_id": user_id, "role": role}
    if permissions is not None:
        row["permissions"] = permissions
    db.table(client, "business_members").insert(row).execute()


def set_access(client, business_id: str, user_id: str, role: str | None, permissions: list[str] | None) -> int:
    """Change someone's role and/or switches at a location. A new role without switches brings its preset."""
    change = ({"role": role} if role else {}) | ({"permissions": permissions} if permissions is not None else {})
    r = (db.table(client, "business_members").update(change)
         .eq("business_id", business_id).eq("user_id", user_id).execute())
    return len(r.data or [])
