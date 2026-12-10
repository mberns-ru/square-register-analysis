"""Organisations: their people, their locations, and accounts an owner creates for someone.

Who may do what is decided by the database (row-level security, the guard triggers and the core.* organisation
functions): every call here runs as the signed-in user. These functions check input first and turn refusals into
messages a person can act on.

Creating an account is the one step that needs Supabase's secret key (models/auth_admin.py). It happens only after
the database has confirmed, as the signed-in user, that they are an owner or admin of the organisation; adding the
new account to the organisation and its locations then runs as that user again.
"""

from __future__ import annotations

from dataclasses import dataclass

from models.repositories import orgs as repo
from utils.security import (BUSINESS_ROLES, ORG_ROLES, clean_permissions, normalize_email, temporary_password)


class OrgError(Exception):
    pass


def _friendly(e: Exception) -> OrgError:
    msg = str(getattr(e, "message", "") or e)
    if "row-level security" in msg or "permission denied" in msg:
        return OrgError("You don't have permission to do that in this organisation.")
    if "duplicate key" in msg and "business_members" in msg:
        return OrgError("That person is already at this location.")
    return OrgError(msg or "Something went wrong. Please try again.")


def _call(fn, *args):
    try:
        return fn(*args)
    except OrgError:
        raise
    except Exception as e:  # noqa: BLE001
        raise _friendly(e) from e


def _org_role(role: str) -> str:
    if role not in ORG_ROLES:
        raise OrgError(f"Organisation role must be one of: {', '.join(ORG_ROLES)}.")
    return role


def _location(loc: dict) -> tuple[str, str, list[str] | None]:
    role = loc.get("role") or "viewer"
    if role not in BUSINESS_ROLES:
        raise OrgError(f"Role must be one of: {', '.join(BUSINESS_ROLES)}.")
    perms = loc.get("permissions")
    try:
        perms = None if perms is None else clean_permissions(perms)
    except ValueError as e:
        raise OrgError(str(e)) from e
    return str(loc["business_id"]), role, perms


# Reading -------------------------------------------------------------------------------------------------
def my_organisations(client) -> list[dict]:
    return _call(repo.mine, client)


def managed(client, org_id: str) -> bool:
    """Is the caller an owner or admin of this organisation (asked of the database)?"""
    return any(str(o["org_id"]) == str(org_id) and o["my_role"] in ("owner", "admin") for o in my_organisations(client))


def people(client, org_id: str) -> list[dict]:
    return _call(repo.people, client, org_id)


# People --------------------------------------------------------------------------------------------------
def add_person(client, org_id: str, email: str, org_role: str = "member", locations: list[dict] = ()) -> str:
    """Add an existing account to the organisation (and, optionally, to locations). Returns their user id."""
    valid = normalize_email(email)
    if valid is None:
        raise OrgError("Please enter a valid email address.")
    _org_role(org_role)
    locs = [_location(loc) for loc in locations]
    uid = _call(repo.add_by_email, client, org_id, valid, org_role)
    for bid, role, perms in locs:
        _call(repo.add_to_location, client, bid, uid, role, perms)
    return str(uid)


def set_org_role(client, org_id: str, user_id: str, role: str) -> None:
    _org_role(role)
    if not _call(repo.set_role, client, org_id, user_id, role):
        raise OrgError("Only owners and admins of the organisation can change roles.")


def remove_person(client, org_id: str, user_id: str) -> None:
    """Remove someone from the organisation and every one of its locations."""
    if not _call(repo.remove, client, org_id, user_id):
        raise OrgError("Only owners and admins of the organisation can remove people.")


def give_location(client, business_id: str, user_id: str, role: str = "viewer",
                  permissions: list[str] | None = None) -> None:
    """Add someone already in the organisation to one of its locations."""
    bid, role, perms = _location({"business_id": business_id, "role": role, "permissions": permissions})
    _call(repo.add_to_location, client, bid, user_id, role, perms)


def set_access(client, business_id: str, user_id: str, role: str | None = None,
               permissions: list[str] | None = None) -> None:
    """Change someone's role (which brings its preset switches) and/or their switches at a location."""
    if role is None and permissions is None:
        raise OrgError("Nothing to change.")
    if role is not None and role not in BUSINESS_ROLES:
        raise OrgError(f"Role must be one of: {', '.join(BUSINESS_ROLES)}.")
    try:
        perms = None if permissions is None else clean_permissions(permissions)
    except ValueError as e:
        raise OrgError(str(e)) from e
    if not _call(repo.set_access, client, business_id, user_id, role, perms):
        raise OrgError("Only people who manage this location's team can change access.")


def rename(client, org_id: str, name: str) -> None:
    if not name.strip():
        raise OrgError("Please enter a name.")
    if not _call(repo.rename, client, org_id, name.strip()):
        raise OrgError("Only owners and admins of the organisation can rename it.")


# New accounts --------------------------------------------------------------------------------------------
@dataclass
class NewAccount:
    user_id: str
    email: str
    temporary_password: str | None  # None when the email already had an account (they keep their password)
    existing: bool
    email_sent: bool = False         # an invite / confirmation email went out (see AccountCreator.create)


def create_account(client, creator, org_id: str, email: str, full_name: str = "", org_role: str = "member",
                   locations: list[dict] = (), is_app_admin: bool = False, invite: dict | None = None) -> NewAccount:
    """Create an account for someone (email + temporary password) and add them to the organisation and the given
    locations ([{business_id, role, permissions?}]). If the email already has an account, they are added instead.

    `creator` is a models.auth_admin.AccountCreator (None when the server has no secret key). The caller must be
    an owner or admin of the organisation (or an app admin); that is checked with the database before the secret
    key is used. Share the temporary password with the person directly; they change it after signing in."""
    from models.auth_admin import AccountExists, AdminAuthError

    valid = normalize_email(email)
    if valid is None:
        raise OrgError("Please enter a valid email address.")
    _org_role(org_role)
    locs = [_location(loc) for loc in locations]
    if not (is_app_admin or managed(client, org_id)):
        raise OrgError("Only owners and admins of the organisation can create accounts.")
    if creator is None:
        raise OrgError("Creating accounts isn't set up on this server (it needs SUPABASE_SERVICE_ROLE_KEY). "
                       "Ask the person to sign up, then add them by email.")
    password, existing, sent = temporary_password(), False, False
    try:
        if invite:  # unconfirmed until they click the emailed link; the email can show the temporary password
            creator.create(valid, password, full_name.strip(), invite)
            sent = creator.send_confirmation(valid, invite.get("redirect_to"))
        else:
            creator.create(valid, password, full_name.strip())
    except AccountExists:
        password, existing = None, True
    except AdminAuthError as e:
        raise OrgError(str(e)) from e
    try:
        uid = add_person(client, org_id, valid, org_role, [{"business_id": b, "role": r, "permissions": p}
                                                           for b, r, p in locs])
    except OrgError as e:
        if existing:
            raise
        raise OrgError(f"The account for {valid} was created, but adding them didn't work: {e} "
                       "Add them by email to try again.") from e
    return NewAccount(uid, valid, password, existing, sent)
