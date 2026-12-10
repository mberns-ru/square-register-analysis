"""Creating accounts with Supabase Auth's admin API: the one place the secret (service_role) key is used.

That key bypasses row-level security, so it is kept narrow on purpose:
- it only ever calls POST /auth/v1/admin/users (create one user); there is no database client here, so it can't
  read or change any data;
- callers (services/orgs.py) first confirm through the database, as the signed-in user, that they are an owner or
  admin of the organisation; adding the new account to the organisation and its locations then also runs as that
  user, so the database's rules still decide what they may give;
- the key comes from server-side settings (SUPABASE_SERVICE_ROLE_KEY) and never reaches a browser.
"""

from __future__ import annotations

import base64
import json

import httpx

TIMEOUT_SECONDS = 20


class AdminAuthError(Exception):
    pass


class AccountExists(AdminAuthError):
    pass


def _is_secret(key: str) -> bool:
    if key.startswith("sb_secret_"):
        return True
    parts = key.split(".")
    if len(parts) == 3:
        try:
            return json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))).get("role") == "service_role"
        except (ValueError, json.JSONDecodeError):
            return False
    return False


class AccountCreator:
    """create(email, password, full_name) -> new user id. Construct with the project URL and the secret key."""

    def __init__(self, url: str, secret_key: str, transport: httpx.BaseTransport | None = None):
        if not _is_secret(secret_key):
            raise AdminAuthError("SUPABASE_SERVICE_ROLE_KEY must be the project's secret (service_role) key.")
        self._url = url.rstrip("/") + "/auth/v1/admin/users"
        self._headers = {"apikey": secret_key, "Authorization": f"Bearer {secret_key}"}
        self._transport = transport

    def __repr__(self) -> str:  # never show the key
        return "AccountCreator(<secret key hidden>)"

    def create(self, email: str, password: str, full_name: str = "", invite: dict | None = None) -> str:
        """Create the account. With `invite` ({"invited_by", "organisation"}), it starts unconfirmed: the person
        must click the link in the confirmation email (send_confirmation) before they can sign in, and the email
        can show who invited them and their temporary password (kept in the account's details only until they
        choose their own; services/auth.change_password clears it)."""
        meta = {"full_name": full_name, "must_change_password": True}
        if invite:
            meta |= {"invited_by": invite.get("invited_by", ""), "organisation": invite.get("organisation", ""),
                     "temp_password": password}
        body = {"email": email, "password": password, "email_confirm": not invite,
                # read by handle_new_user(): a profile, and no business of their own (no business_name)
                "user_metadata": meta}
        try:
            with httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport) as http:
                r = http.post(self._url, json=body, headers=self._headers)
        except httpx.HTTPError as e:
            raise AdminAuthError("Can't reach the account server. Check your connection and try again.") from e
        if r.status_code in (200, 201):
            return r.json()["id"]
        msg = ""
        try:
            data = r.json()
            msg = str(data.get("msg") or data.get("message") or data.get("error_description") or data.get("error") or "")
        except ValueError:
            pass
        if r.status_code == 422 and "already" in msg.lower():
            raise AccountExists("An account already uses that email.")
        if r.status_code in (401, 403):
            raise AdminAuthError("The server's secret key was refused. Check SUPABASE_SERVICE_ROLE_KEY.")
        raise AdminAuthError(msg or f"Couldn't create the account (error {r.status_code}).")


    def send_confirmation(self, email: str, redirect_to: str | None = None) -> bool:
        """Ask Supabase to email the confirmation link (its "Confirm signup" template) to a new, unconfirmed account.
        True when Supabase accepted it. The link leads back to `redirect_to` (the app's sign-in page) if that's on
        the project's Redirect URLs."""
        body = {"type": "signup", "email": email}
        params = {}
        if redirect_to:
            body["options"] = {"email_redirect_to": redirect_to}
            params["redirect_to"] = redirect_to
        try:
            with httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport) as http:
                r = http.post(self._url.replace("/admin/users", "/resend"), json=body, params=params,
                              headers=self._headers)
        except httpx.HTTPError:
            return False
        return r.status_code in (200, 201, 204)


def from_settings() -> AccountCreator | None:
    """The account creator, or None when the server has no secret key (owners can still add existing accounts)."""
    import config

    s = config.get_settings()
    if not (s.supabase_url and s.supabase_service_role_key):
        return None
    return AccountCreator(s.supabase_url, s.supabase_service_role_key.get_secret_value())
