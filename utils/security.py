"""Account rules shared by sign-up, password reset and team management (pure checks, no I/O)."""

from __future__ import annotations

import re

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD = 8
BUSINESS_ROLES = ("owner", "manager", "viewer")  # per location (business)
ORG_ROLES = ("owner", "admin", "member")          # per organisation
APP_ROLES = ("user", "admin")                     # app-wide

# Per-person switches at a location (the database enforces them: migration 20261209000000_organisations.sql).
# Everyone at a location reads and uploads sales data; owners always have every switch.
PERMISSIONS = ("edit_expenses", "view_pnl", "use_analyst", "manage_team")
PERMISSION_LABELS = {"edit_expenses": "Edit expenses", "view_pnl": "See profit & loss",
                     "use_analyst": "Use the AI analyst", "manage_team": "Manage the team"}
_PRESETS = {"owner": PERMISSIONS, "manager": ("edit_expenses", "view_pnl", "use_analyst"),
            "viewer": ("view_pnl", "use_analyst")}


def role_preset(role: str) -> list[str]:
    """The switches a role starts with (same as private.role_preset in the database)."""
    return sorted(_PRESETS.get(role, ()))


def allowed(business: dict | None, perm: str) -> bool:
    """May the person do `perm` ("upload" or one of PERMISSIONS) at this business? `business` is an entry of
    Account.businesses ({role, permissions, ...}); role "admin" is an app admin's read-only view."""
    if not business:
        return False
    role = business.get("role")
    if perm == "upload":
        return role in BUSINESS_ROLES
    if role == "owner":
        return True
    perms = business.get("permissions")
    if perms is None:  # an older server that doesn't send permissions: the role's preset
        perms = role_preset(role) if role in BUSINESS_ROLES else ()
    return perm in perms


def clean_permissions(perms) -> list[str]:
    """Known switches only, sorted and without repeats; raises ValueError for an unknown one."""
    perms = list(perms or [])
    unknown = sorted(set(perms) - set(PERMISSIONS))
    if unknown:
        raise ValueError(f"Unknown permission: {', '.join(unknown)}. Choose from: {', '.join(PERMISSIONS)}.")
    return sorted(set(perms))


def temporary_password(length: int = 14) -> str:
    """A random password for an account an owner creates; they share it, the person changes it after signing in.
    Letters and digits only (easy to read out), always with both."""
    import secrets
    import string

    chars = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(chars) for _ in range(length))
        if any(c.isdigit() for c in pw) and any(c.isalpha() for c in pw):
            return pw


def normalize_email(email: str | None) -> str | None:
    """Trimmed, lower-cased email, or None if it isn't a valid address."""
    email = (email or "").strip().lower()
    return email if EMAIL_RE.match(email) else None


def password_problem(password: str, confirm: str | None = None) -> str | None:
    """Why a new password can't be used, or None if it's fine."""
    if len(password or "") < MIN_PASSWORD:
        return f"Password must be at least {MIN_PASSWORD} characters."
    if confirm is not None and password != confirm:
        return "Passwords don't match."
    return None
