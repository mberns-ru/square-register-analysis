"""Account rules shared by sign-up, password reset and team management (pure checks, no I/O)."""

from __future__ import annotations

import re

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MIN_PASSWORD = 8
BUSINESS_ROLES = ("owner", "manager", "viewer")  # per business
APP_ROLES = ("user", "admin")                     # app-wide
EDITOR_ROLES = ("owner", "manager")               # may upload sales data and edit expenses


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
