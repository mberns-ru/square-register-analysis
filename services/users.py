"""Team management and app roles, with input checks and plain-language errors.

Who may do what is decided by the database (row-level security and the core.* team functions); these functions
validate input first and turn refusals into messages a person can act on.
"""

from __future__ import annotations

from models.repositories import users as repo
from utils.security import APP_ROLES, BUSINESS_ROLES, normalize_email


class TeamError(Exception):
    pass


def _friendly(e: Exception) -> TeamError:
    msg = str(getattr(e, "message", "") or e)
    if "row-level security" in msg or "permission denied" in msg:
        return TeamError("Only owners and people who manage the team can change it.")
    return TeamError(msg or "Something went wrong. Please try again.")


def _call(fn, *args):
    try:
        return fn(*args)
    except TeamError:
        raise
    except Exception as e:  # noqa: BLE001
        raise _friendly(e) from e


def list_team(client, business_id: str) -> list[dict]:
    return _call(repo.team, client, business_id)


def add_member(client, business_id: str, email: str, role: str) -> str:
    """Add an existing account to the business by email. Returns their user id."""
    valid = normalize_email(email)
    if valid is None:
        raise TeamError("Please enter a valid email address.")
    if role not in BUSINESS_ROLES:
        raise TeamError(f"Role must be one of: {', '.join(BUSINESS_ROLES)}.")
    return _call(repo.add_by_email, client, business_id, valid, role)


def change_role(client, business_id: str, user_id: str, role: str) -> None:
    if role not in BUSINESS_ROLES:
        raise TeamError(f"Role must be one of: {', '.join(BUSINESS_ROLES)}.")
    if not _call(repo.set_role, client, business_id, user_id, role):
        raise TeamError("Only owners and people who manage the team can change roles.")


def remove_member(client, business_id: str, user_id: str) -> None:
    if not _call(repo.remove, client, business_id, user_id):
        raise TeamError("Only owners and people who manage the team can remove people.")


def list_users(client) -> list[dict]:
    """Every account (admins only)."""
    return _call(repo.all_users, client)


def set_app_role(client, user_id: str, role: str) -> None:
    if role not in APP_ROLES:
        raise TeamError(f"App role must be one of: {', '.join(APP_ROLES)}.")
    _call(repo.set_app_role, client, user_id, role)
