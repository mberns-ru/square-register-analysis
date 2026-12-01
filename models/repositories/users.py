"""Profiles, teams and app roles (core.team / core.add_member_by_email / core.admin_users / core.set_app_role)."""

from __future__ import annotations

from models import db


def app_role(client, user_id: str) -> str:
    rows = db.table(client, "profiles").select("app_role").eq("id", user_id).execute().data
    return rows[0]["app_role"] if rows else "user"


def team(client, business_id: str) -> list[dict]:
    """[{user_id, full_name, email, role, joined_at}], owners first (members and admins only)."""
    return db.rpc(client, "core.team", {"p_business": business_id}) or []


def add_by_email(client, business_id: str, email: str, role: str) -> str:
    return db.rpc(client, "core.add_member_by_email", {"p_business": business_id, "p_email": email, "p_role": role})


def set_role(client, business_id: str, user_id: str, role: str) -> int:
    """Rows changed (0 when row-level security hides the membership from the caller)."""
    r = (db.table(client, "business_members").update({"role": role})
         .eq("business_id", business_id).eq("user_id", user_id).execute())
    return len(r.data or [])


def remove(client, business_id: str, user_id: str) -> int:
    r = db.table(client, "business_members").delete().eq("business_id", business_id).eq("user_id", user_id).execute()
    return len(r.data or [])


def all_users(client) -> list[dict]:
    """[{user_id, email, full_name, app_role, businesses, created_at}] (admins only)."""
    return db.rpc(client, "core.admin_users", {}) or []


def set_app_role(client, user_id: str, role: str) -> None:
    db.rpc(client, "core.set_app_role", {"p_user": user_id, "p_role": role})


def whoami(client) -> list[dict]:
    """[{user_id, email, full_name, app_role}] for the client's access token (empty if it has no user)."""
    return db.rpc(client, "core.whoami", {}) or []
