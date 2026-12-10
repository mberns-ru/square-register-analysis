"""Supabase authentication: sign in, sign up, password reset, sign out and business membership.

Framework-free: every function takes the Supabase client to use and returns plain data, so the same code serves
the Streamlit app (frontend/session.py keeps one client per browser session) and, later, the API (one client per
request). The client must carry the signed-in user's token so row-level security limits them to their own
business; never pass a client built with the service_role key.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from models import db
from models.repositories import businesses, users

from utils.security import MIN_PASSWORD, allowed, normalize_email, password_problem  # noqa: F401  (MIN_PASSWORD: login page)


def make_client(url: str, key: str):
    """A Supabase client for one user session (publishable/anon key only; secret keys are refused)."""
    return db.make_client(url, key)


@dataclass
class Account:
    user_id: str
    email: str
    full_name: str = ""
    businesses: list[dict] = field(default_factory=list)  # see refresh_businesses; role "admin" = read-only view
    app_role: str = "user"  # "admin": sees every business and manages teams
    tokens: dict | None = field(default=None, repr=False)  # {access_token, refresh_token, expires_in} after sign-in
    must_change_password: bool = False  # signed in with a temporary password an owner created

    @property
    def is_admin(self) -> bool:
        return self.app_role == "admin"

    def can(self, perm: str, business_id: str | None = None) -> bool:
        """May they do `perm` ("upload" or a utils.security.PERMISSIONS switch) at this business? App admins
        manage every team."""
        if perm == "manage_team" and self.is_admin:
            return True
        return allowed(self.business(business_id), perm)

    def organisations(self) -> list[dict]:
        """[{org_id, name, role}] the account works in, from its locations (role None: member of a location only)."""
        seen = {}
        for b in self.businesses:
            if b.get("org_id") and b["org_id"] not in seen:
                seen[b["org_id"]] = {"org_id": b["org_id"], "name": b.get("org_name") or "", "role": b.get("org_role")}
        return sorted(seen.values(), key=lambda o: o["name"].lower())

    def business(self, business_id: str | None = None) -> dict | None:
        """The business with this id, else the first one the user belongs to."""
        for b in self.businesses:
            if b["business_id"] == business_id:
                return b
        return self.businesses[0] if self.businesses else None


class AuthError(Exception):
    pass


FRIENDLY = [
    (r"invalid login credentials", "That email and password don't match an account."),
    (r"email not confirmed", "Please confirm your email first. Check your inbox for the link."),
    (r"user already registered|already been registered", "An account with this email already exists. Try signing in."),
    (r"password should be at least|weak password", f"Choose a stronger password (at least {MIN_PASSWORD} characters)."),
    (r"error sending (confirmation|recovery|magic link)|email address not authorized|sending email",
     "We couldn't send the email this step needs. The app's email service isn't set up for this address yet. "
     "Please contact the app owner."),
    (r"email rate limit", "Too many emails were sent recently. Please wait an hour and try again."),
    (r"rate limit|too many requests|security purposes", "Too many attempts. Please wait a minute and try again."),
    (r"token has expired|invalid.*(otp|token)", "That code is wrong or has expired. Request a new one."),
    (r"unable to validate email|invalid format", "Please enter a valid email address."),
    (r"connect|timed out|name or service|getaddrinfo|network", "Can't reach the account server. Check your connection and try again."),
]


def _friendly(e: Exception) -> AuthError:
    msg = str(getattr(e, "message", "") or e)
    for pat, text in FRIENDLY:
        if re.search(pat, msg, re.I):
            return AuthError(text)
    return AuthError(msg or "Something went wrong. Please try again.")


def _validate_email(email: str) -> str:
    valid = normalize_email(email)
    if valid is None:
        raise AuthError("Please enter a valid email address.")
    return valid


# Actions ------------------------------------------------------------------------------------------------
def sign_in(client, email: str, password: str) -> Account:
    email = _validate_email(email)
    if not password:
        raise AuthError("Please enter your password.")
    try:
        res = client.auth.sign_in_with_password({"email": email, "password": password})
    except Exception as e:  # noqa: BLE001
        raise _friendly(e) from e
    return _with_tokens(load_account(client, res.user), res.session)


def sign_up(client, email: str, password: str, confirm: str, full_name: str, business_name: str,
            redirect_to: str | None = None) -> Account | None:
    """Returns the account if signed in right away, or None if Supabase asks the user to confirm their email.
    `redirect_to` is where the confirmation link sends them afterwards (the app's sign-in page); Supabase only
    honours it if it's on the project's Redirect URLs list, else it uses the project's Site URL."""
    email = _validate_email(email)
    if not full_name.strip():
        raise AuthError("Please enter your name.")
    if not business_name.strip():
        raise AuthError("Please enter your business name.")
    if problem := password_problem(password, confirm):
        raise AuthError(problem)
    try:
        options = {"data": {"full_name": full_name.strip(), "business_name": business_name.strip()}}
        # (data is read by the handle_new_user() trigger, which creates the profile and the business)
        if redirect_to and redirect_to.startswith(("https://", "http://")):
            options["email_redirect_to"] = redirect_to
        res = client.auth.sign_up({"email": email, "password": password, "options": options})
    except Exception as e:  # noqa: BLE001
        raise _friendly(e) from e
    if res.user is not None and not (res.user.identities or []):
        # Supabase returns a user with no identities when the email is already registered
        raise AuthError("An account with this email already exists. Try signing in.")
    if res.session is None:
        return None
    return _with_tokens(load_account(client, res.user), res.session)


def send_reset_code(client, email: str) -> None:
    email = _validate_email(email)
    try:
        client.auth.reset_password_for_email(email)
    except Exception as e:  # noqa: BLE001
        raise _friendly(e) from e


def reset_password(client, email: str, code: str, new_password: str, confirm: str) -> Account:
    email = _validate_email(email)
    if problem := password_problem(new_password, confirm):
        raise AuthError(problem)
    try:
        res = client.auth.verify_otp({"email": email, "token": code.strip(), "type": "recovery"})
        client.auth.update_user({"password": new_password})
    except Exception as e:  # noqa: BLE001
        raise _friendly(e) from e
    return _with_tokens(load_account(client, res.user), res.session)


def change_password(client, acct: Account, new_password: str, confirm: str) -> None:
    """Set a new password for the signed-in user (and clear the temporary-password flag)."""
    if problem := password_problem(new_password, confirm):
        raise AuthError(problem)
    try:
        client.auth.update_user({"password": new_password,
                                 "data": {"must_change_password": False, "temp_password": None}})
    except Exception as e:  # noqa: BLE001
        raise _friendly(e) from e
    acct.must_change_password = False


def change_password_with_token(url: str, anon_key: str, access_token: str, new_password: str, confirm: str,
                               transport=None) -> None:
    """The same for the API, which holds only the caller's access token: Supabase Auth's PUT /auth/v1/user."""
    import httpx

    if problem := password_problem(new_password, confirm):
        raise AuthError(problem)
    try:
        with httpx.Client(timeout=20, transport=transport) as http:
            r = http.put(url.rstrip("/") + "/auth/v1/user",
                         headers={"apikey": anon_key, "Authorization": f"Bearer {access_token}"},
                         json={"password": new_password,
                               "data": {"must_change_password": False, "temp_password": None}})
    except httpx.HTTPError as e:
        raise _friendly(e) from e
    if r.status_code >= 400:
        try:
            msg = r.json().get("msg") or r.json().get("message") or ""
        except ValueError:
            msg = ""
        raise _friendly(Exception(msg or f"error {r.status_code}"))


def sign_out(client) -> None:
    """End the session on the server. Never raises: signing out locally must always work."""
    try:
        client.auth.sign_out()
    except Exception:  # noqa: BLE001
        pass


def create_business(client, acct: Account, name: str, org_id: str | None = None) -> None:
    """Create a business owned by acct (a database trigger adds the owner membership) in organisation org_id (or
    a new one of its own), then reload memberships."""
    if not name.strip():
        raise AuthError("Please enter your business name.")
    try:
        businesses.create(client, name.strip(), acct.user_id, org_id)
    except Exception as e:  # noqa: BLE001
        raise _friendly(e) from e
    refresh_businesses(client, acct)


def refresh_businesses(client, acct: Account) -> None:
    """Reload acct.businesses, sorted by name: [{business_id, name, role, permissions, org_id, org_name,
    org_role}]. Locations run through an organisation (as its owner or admin) count as owned; an app admin's
    other locations appear with role "admin" (read-only)."""
    try:
        acct.app_role = users.app_role(client, acct.user_id)
        rows = [{"business_id": str(r["business_id"]), "name": r["business_name"], "role": r["role"] or "admin",
                 "permissions": list(r["permissions"] or []), "org_id": str(r["org_id"]) if r["org_id"] else None,
                 "org_name": r["org_name"], "org_role": r["org_role"]}
                for r in businesses.access(client)]
    except Exception as e:  # noqa: BLE001
        raise _friendly(e) from e
    acct.businesses = sorted(rows, key=lambda b: b["name"].lower())


def load_account(client, user) -> Account:
    """Build the Account for a Supabase user, with their business memberships."""
    meta = getattr(user, "user_metadata", None) or {}
    acct = Account(user_id=str(user.id), email=user.email or "",
                   full_name=meta.get("full_name") or meta.get("name") or "",
                   must_change_password=bool(meta.get("must_change_password")))
    refresh_businesses(client, acct)
    return acct


def _with_tokens(acct: Account, session) -> Account:
    if session is not None and getattr(session, "access_token", None):
        acct.tokens = {"access_token": session.access_token, "refresh_token": getattr(session, "refresh_token", None),
                       "expires_in": getattr(session, "expires_in", None)}
    return acct


def refresh_tokens(client, refresh_token: str) -> dict:
    """New access/refresh tokens for a refresh token (API clients call this before the access token expires)."""
    try:
        res = client.auth.refresh_session(refresh_token)
    except Exception as e:  # noqa: BLE001
        raise _friendly(e) from e
    if res.session is None:
        raise AuthError("Your session has ended. Please sign in again.")
    return {"access_token": res.session.access_token, "refresh_token": res.session.refresh_token,
            "expires_in": getattr(res.session, "expires_in", None)}


class NotSignedIn(AuthError):
    pass


def account_from_token(client) -> Account:
    """The Account for the access token `client` carries. The database checks the token (signature, expiry)
    before answering, so this fails with NotSignedIn for a missing, forged or expired token."""
    try:
        rows = users.whoami(client)
    except Exception as e:  # noqa: BLE001
        raise NotSignedIn("Please sign in again.") from e
    if not rows:
        raise NotSignedIn("Please sign in again.")
    me = rows[0]
    acct = Account(user_id=str(me["user_id"]), email=me["email"] or "", full_name=me["full_name"] or "")
    refresh_businesses(client, acct)
    return acct
