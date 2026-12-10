"""Organisations over the API (TestClient -> endpoints -> services -> PostgREST -> PostgreSQL), per-person
permissions on the data endpoints, and the account creator that holds the secret key."""

from __future__ import annotations

import json

import httpx
import pytest

from endpoints import orgs as org_endpoints
from models import auth_admin
from tests.db.conftest import new_user
from tests.db.test_api_db import api, bearer, people  # noqa: F401  (fixtures)


class FakeCreator:
    """Stands in for Supabase's admin API: makes the auth user the way Supabase does (fires handle_new_user)."""

    def __init__(self, conn):
        self.conn, self.calls, self.invites, self.confirmations = conn, [], [], []

    def create(self, email, password, full_name="", invite=None):
        self.calls.append(email)
        self.invites.append(invite)
        if self.conn.execute("select 1 from auth.users where lower(email) = %s", (email,)).fetchone():
            raise auth_admin.AccountExists("An account already uses that email.")
        return new_user(self.conn, full_name, None, email=email)

    def send_confirmation(self, email, redirect_to=None):
        self.confirmations.append((email, redirect_to))
        return True


@pytest.fixture
def org(api, people, committed):  # noqa: F811
    creator = FakeCreator(committed)
    api.client.app.dependency_overrides[org_endpoints.account_creator] = lambda: creator
    org_id = str(committed.execute("select org_id from public.businesses where business_id = %s",
                                   (people["bid"],)).fetchone()[0])
    return {**people, "org": org_id, "creator": creator}


def _email(org, who):
    return f"{who}-{org['tag']}@example.com"


# Organisations ---------------------------------------------------------------------------------------
def test_owner_sees_their_organisation(api, org):  # noqa: F811
    r = api.client.get("/api/organisations", headers=bearer(org["owner"]))
    assert r.status_code == 200
    mine = next(o for o in r.json() if o["org_id"] == org["org"])
    assert mine["my_role"] == "owner" and mine["locations"] == 1
    me = api.client.get("/api/me", headers=bearer(org["owner"])).json()
    b = next(b for b in me["businesses"] if b["business_id"] == org["bid"])
    assert b["org_id"] == org["org"] and b["org_role"] == "owner" and set(b["permissions"]) == {
        "edit_expenses", "manage_team", "use_analyst", "view_pnl"}


def test_owner_creates_an_account_with_location_access(api, org):  # noqa: F811
    email = _email(org, "newhire")
    r = api.client.post(f"/api/organisations/{org['org']}/accounts", headers=bearer(org["owner"]), json={
        "email": email.upper(), "full_name": "New Hire", "org_role": "member",
        "locations": [{"business_id": org["bid"], "role": "viewer", "permissions": ["view_pnl"]}]})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["email"] == email and not body["existing"] and len(body["temporary_password"]) == 14
    assert org["creator"].calls == [email]
    people_now = api.client.get(f"/api/organisations/{org['org']}/people", headers=bearer(org["owner"])).json()
    hire = next(p for p in people_now if p["email"] == email)
    assert hire["org_role"] == "member" and hire["full_name"] == "New Hire"
    assert hire["locations"] == [{"business_id": org["bid"], "name": hire["locations"][0]["name"], "role": "viewer",
                                  "permissions": ["view_pnl"]}]
    # they can sign in and read the location's data, with exactly that access
    me = api.client.get("/api/me", headers=bearer(body["user_id"])).json()
    assert [(b["role"], b["permissions"]) for b in me["businesses"]] == [("viewer", ["view_pnl"])]


def test_creating_an_account_for_an_existing_email_adds_them(api, org):  # noqa: F811
    r = api.client.post(f"/api/organisations/{org['org']}/accounts", headers=bearer(org["owner"]),
                        json={"email": f"out-{org['tag']}@example.com", "org_role": "admin"})
    assert r.status_code == 201 and r.json()["existing"] and r.json()["temporary_password"] is None
    me = api.client.get("/api/me", headers=bearer(org["outsider"])).json()
    assert org["bid"] in {b["business_id"] for b in me["businesses"]}  # an org admin runs every location


@pytest.mark.parametrize("who", ["manager", "viewer", "outsider"])
def test_only_org_owners_and_admins_create_accounts(api, org, who):  # noqa: F811
    r = api.client.post(f"/api/organisations/{org['org']}/accounts", headers=bearer(org[who]),
                        json={"email": _email(org, f"x-{who}")})
    assert r.status_code == 403 and "Only owners and admins" in r.json()["detail"]
    assert org["creator"].calls == []  # refused before the secret key was ever used


def test_without_a_secret_key_owners_add_existing_accounts(api, org):  # noqa: F811
    api.client.app.dependency_overrides[org_endpoints.account_creator] = lambda: None
    h = bearer(org["owner"])
    r = api.client.post(f"/api/organisations/{org['org']}/accounts", headers=h, json={"email": _email(org, "y")})
    assert r.status_code == 503 and "SUPABASE_SERVICE_ROLE_KEY" in r.json()["detail"]
    r = api.client.post(f"/api/organisations/{org['org']}/people", headers=h,
                        json={"email": f"out-{org['tag']}@example.com",
                              "locations": [{"business_id": org["bid"], "role": "manager"}]})
    assert r.status_code == 201
    out = next(p for p in r.json() if p["user_id"] == org["outsider"])
    assert out["locations"][0]["permissions"] == ["edit_expenses", "use_analyst", "view_pnl"]  # manager preset


def test_org_people_is_for_owners_and_admins(api, org):  # noqa: F811
    assert api.client.get(f"/api/organisations/{org['org']}/people", headers=bearer(org["viewer"])).status_code == 403


def test_org_owner_adds_a_location(api, org, committed):  # noqa: F811
    r = api.client.post(f"/api/organisations/{org['org']}/locations", headers=bearer(org["owner"]),
                        json={"name": f"Campus {org['tag']}"})
    assert r.status_code == 201
    assert any(b["name"] == f"Campus {org['tag']}" and b["org_id"] == org["org"] for b in r.json())
    r = api.client.post(f"/api/organisations/{org['org']}/locations", headers=bearer(org["outsider"]),
                        json={"name": "Not mine"})
    assert r.status_code == 403


def test_org_role_rules(api, org):  # noqa: F811
    base, h = f"/api/organisations/{org['org']}/people", bearer(org["owner"])
    assert api.client.put(f"{base}/{org['manager']}/role", headers=h, json={"role": "admin"}).status_code == 204
    # the new admin can't make anyone an owner, and nobody changes their own role
    r = api.client.put(f"{base}/{org['viewer']}/role", headers=bearer(org["manager"]), json={"role": "owner"})
    assert r.status_code == 403 and "organisation owners" in r.json()["detail"]
    r = api.client.put(f"{base}/{org['owner']}/role", headers=h, json={"role": "member"})
    assert r.status_code == 403 and "your own" in r.json()["detail"]
    assert api.client.delete(f"{base}/{org['viewer']}", headers=bearer(org["manager"])).status_code == 204
    me = api.client.get("/api/me", headers=bearer(org["viewer"])).json()
    assert org["bid"] not in {b["business_id"] for b in me["businesses"]}  # removed from its locations too


# Per-person switches on the data endpoints -------------------------------------------------------------
def test_switches_decide_what_the_api_allows(api, org):  # noqa: F811
    base = f"/api/businesses/{org['bid']}"
    h = bearer(org["viewer"])
    assert api.client.get(f"{base}/expenses", headers=h).status_code == 200  # viewers start with view_pnl
    r = api.client.patch(f"{base}/team/{org['viewer']}", headers=bearer(org["owner"]), json={"permissions": []})
    assert r.status_code == 200
    assert next(m for m in r.json() if m["user_id"] == org["viewer"])["permissions"] == []
    assert api.client.get(f"{base}/expenses", headers=h).status_code == 403
    assert api.client.get(f"{base}/reports/pnl", headers=h).status_code == 403
    r = api.client.post(f"{base}/analyst/ask", headers=h, json={"question": "How was July?"})
    assert r.status_code == 403 and "AI analyst" in r.json()["detail"]
    assert api.client.get(f"{base}/overview", headers=h).status_code == 200  # sales data stays readable
    assert api.client.post(f"{base}/uploads", headers=h).status_code == 422  # and uploadable (no files sent)
    api.client.patch(f"{base}/team/{org['viewer']}", headers=bearer(org["owner"]),
                     json={"permissions": ["edit_expenses"]})
    assert api.client.put(f"{base}/expenses", headers=h, json=[]).status_code == 200


def test_team_leads_can_only_give_what_they_have(api, org):  # noqa: F811
    base, owner = f"/api/businesses/{org['bid']}", bearer(org["owner"])
    api.client.patch(f"{base}/team/{org['manager']}", headers=owner, json={"permissions": ["manage_team", "view_pnl"]})
    lead = bearer(org["manager"])
    r = api.client.patch(f"{base}/team/{org['viewer']}", headers=lead, json={"permissions": ["edit_expenses"]})
    assert r.status_code == 403 and "permissions you have yourself" in r.json()["detail"]
    r = api.client.patch(f"{base}/team/{org['viewer']}", headers=lead, json={"role": "owner"})
    assert r.status_code == 403 and "make someone an owner" in r.json()["detail"]
    assert api.client.patch(f"{base}/team/{org['viewer']}", headers=lead, json={"permissions": []}).status_code == 200
    r = api.client.patch(f"{base}/team/{org['viewer']}", headers=lead, json={"permissions": ["fly"]})
    assert r.status_code == 422


# The account creator (secret key) -------------------------------------------------------------------------
SECRET = "sb_secret_abc123"


def _creator(handler):
    return auth_admin.AccountCreator("https://proj.supabase.co/", SECRET, transport=httpx.MockTransport(handler))


def test_account_creator_calls_only_the_admin_users_endpoint():
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        return httpx.Response(200, json={"id": "u-1"})
    assert _creator(handler).create("a@b.co", "Temp1234pass", "Ann") == "u-1"
    (req,) = seen
    assert (req.method, str(req.url)) == ("POST", "https://proj.supabase.co/auth/v1/admin/users")
    assert req.headers["apikey"] == SECRET and req.headers["authorization"] == f"Bearer {SECRET}"
    body = json.loads(req.content)
    assert body == {"email": "a@b.co", "password": "Temp1234pass", "email_confirm": True,
                    "user_metadata": {"full_name": "Ann", "must_change_password": True}}
    assert SECRET not in repr(_creator(handler))


@pytest.mark.parametrize("status, payload, err", [
    (422, {"msg": "A user with this email address has already been registered"}, auth_admin.AccountExists),
    (401, {"msg": "Invalid API key"}, auth_admin.AdminAuthError),
    (500, {"msg": "Database error creating new user"}, auth_admin.AdminAuthError),
])
def test_account_creator_errors(status, payload, err):
    with pytest.raises(err):
        _creator(lambda req: httpx.Response(status, json=payload)).create("a@b.co", "Temp1234pass")


@pytest.mark.parametrize("key", ["sb_publishable_xyz", "not-a-key"])
def test_account_creator_refuses_anything_but_the_secret_key(key):
    with pytest.raises(auth_admin.AdminAuthError, match="secret"):
        auth_admin.AccountCreator("https://proj.supabase.co", key)


def test_the_app_clients_still_refuse_the_secret_key():
    from models import db
    with pytest.raises(db.UnsafeKeyError):
        db.assert_publishable(SECRET)


def test_secret_key_setting_is_hidden(monkeypatch):
    import config
    monkeypatch.setenv("SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", SECRET)
    s = config.Settings()
    assert SECRET not in repr(s) and s.supabase_service_role_key.get_secret_value() == SECRET


def test_change_password_with_token_calls_supabase_auth_as_the_user():
    from services import auth
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        return httpx.Response(200, json={"id": "u-1"})
    auth.change_password_with_token("https://proj.supabase.co", "sb_publishable_x", "user-token", "new-password-1",
                                    "new-password-1", transport=httpx.MockTransport(handler))
    (req,) = seen
    assert (req.method, str(req.url)) == ("PUT", "https://proj.supabase.co/auth/v1/user")
    assert req.headers["authorization"] == "Bearer user-token" and req.headers["apikey"] == "sb_publishable_x"
    assert json.loads(req.content) == {"password": "new-password-1",
                                       "data": {"must_change_password": False, "temp_password": None}}
    with pytest.raises(auth.AuthError, match="match"):
        auth.change_password_with_token("https://p.co", "k", "t", "new-password-1", "other-password",
                                        transport=httpx.MockTransport(handler))
    with pytest.raises(auth.AuthError):
        auth.change_password_with_token("https://p.co", "k", "t", "new-password-1", "new-password-1",
                                        transport=httpx.MockTransport(lambda r: httpx.Response(422, json={"msg": "Password should be at least 8 characters"})))



def test_an_invited_account_starts_unconfirmed_and_gets_the_confirmation_email():
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        return httpx.Response(200, json={"id": "u-9"})
    c = _creator(handler)
    assert c.create("new@cafe.co", "Temp1234pass", "Nia", {"invited_by": "Olive", "organisation": "Olive's Cafes"}) == "u-9"
    assert c.send_confirmation("new@cafe.co", "https://cafe.example/?confirmed=1")
    made, mailed = seen
    body = json.loads(made.content)
    assert body["email_confirm"] is False  # they must click the emailed link before signing in
    assert body["user_metadata"] == {"full_name": "Nia", "must_change_password": True, "invited_by": "Olive",
                                     "organisation": "Olive's Cafes", "temp_password": "Temp1234pass"}
    assert (mailed.method, mailed.url.path) == ("POST", "/auth/v1/resend")
    assert json.loads(mailed.content) == {"type": "signup", "email": "new@cafe.co",
                                          "options": {"email_redirect_to": "https://cafe.example/?confirmed=1"}}
    assert mailed.url.params["redirect_to"] == "https://cafe.example/?confirmed=1"
    # without an invite (e.g. scripts), the account is ready to use at once and holds no password copy
    _creator(handler).create("x@cafe.co", "Temp1234pass")
    plain = json.loads(seen[-1].content)
    assert plain["email_confirm"] is True and "temp_password" not in plain["user_metadata"]


def test_changing_password_clears_the_temporary_one():
    from services import auth
    seen = []
    auth.change_password_with_token("https://p.co", "k", "t", "new-password-1", "new-password-1",
                                    transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(200, json={})))
    assert json.loads(seen[0].content)["data"] == {"must_change_password": False, "temp_password": None}
