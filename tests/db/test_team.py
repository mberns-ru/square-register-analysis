"""Team management and app roles end to end: services/users.py through PostgREST, and the Settings page's Team and
Admin sections in the running app (signed-in session, real database)."""

from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from services import auth, users
from tests.db.conftest import api_client, new_user

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def team(committed, postgrest_url):
    """Committed: an owner's business, a manager, a viewer, an outsider with an account, and an app admin."""
    tag = uuid.uuid4().hex[:8]
    owner = new_user(committed, "Olive Owner", f"Team Cafe {tag}", email=f"owner-{tag}@example.com")
    bid = str(committed.execute("select business_id from public.business_members where user_id = %s",
                                (owner,)).fetchone()[0])
    people = {"owner": owner, "bid": bid, "url": postgrest_url, "tag": tag}
    for role in ("manager", "viewer"):
        uid = new_user(committed, role.title(), None, email=f"{role}-{tag}@example.com")
        committed.execute("insert into public.business_members values (%s, %s, %s)", (bid, uid, role))
        people[role] = uid
    people["outsider"] = new_user(committed, "Newbie", None, email=f"newbie-{tag}@example.com")
    people["admin"] = new_user(committed, "Ada Admin", None, email=f"admin-{tag}@example.com")
    committed.execute("update public.profiles set app_role = 'admin' where id = %s", (people["admin"],))
    return people


def as_(t, who):
    return api_client(t["url"], t[who])


def emails(t, who="owner"):
    return {m["email"]: m["role"] for m in users.list_team(as_(t, who), t["bid"])}


def test_owner_manages_the_team(team):
    c = as_(team, "owner")
    users.add_member(c, team["bid"], f"  NEWBIE-{team['tag']}@Example.com ", "manager")
    assert emails(team)[f"newbie-{team['tag']}@example.com"] == "manager"
    users.change_role(c, team["bid"], team["outsider"], "viewer")
    users.remove_member(c, team["bid"], team["outsider"])
    assert f"newbie-{team['tag']}@example.com" not in emails(team)


@pytest.mark.parametrize("who", ["manager", "viewer"])
def test_non_owners_get_clear_refusals(team, who):
    c = as_(team, who)
    assert len(users.list_team(c, team["bid"])) == 3  # members can see the team
    with pytest.raises(users.TeamError, match="Only people who manage the team can add"):
        users.add_member(c, team["bid"], f"newbie-{team['tag']}@example.com", "viewer")
    with pytest.raises(users.TeamError, match="manage the team can change roles"):
        users.change_role(c, team["bid"], team["viewer"], "manager")
    with pytest.raises(users.TeamError, match="manage the team can remove"):
        users.remove_member(c, team["bid"], team["viewer"])


def test_outsiders_cannot_see_the_team(team):
    with pytest.raises(users.TeamError, match="Only members"):
        users.list_team(as_(team, "outsider"), team["bid"])


@pytest.mark.parametrize("email, role, err", [
    ("not-an-email", "viewer", "valid email"), ("someone@example.com", "admin", "Role must be one of"),
    ("nobody-at-all@example.com", "viewer", "No account uses that email"),
])
def test_add_member_input_errors(team, email, role, err):
    with pytest.raises(users.TeamError, match=err):
        users.add_member(as_(team, "owner"), team["bid"], email, role)


def test_last_owner_is_protected(team):
    with pytest.raises(users.TeamError, match="at least one owner"):
        users.change_role(as_(team, "owner"), team["bid"], team["owner"], "viewer")
    with pytest.raises(users.TeamError, match="at least one owner"):
        users.remove_member(as_(team, "owner"), team["bid"], team["owner"])


def test_admin_account_sees_every_business_read_only(team):
    c = as_(team, "admin")
    acct = auth.load_account(c, SimpleNamespace(id=team["admin"], email=f"admin-{team['tag']}@example.com",
                                                user_metadata={}))
    assert acct.is_admin and acct.app_role == "admin"
    mine = acct.business(team["bid"])
    assert mine["role"] == "admin"  # a read-only view of a business they don't belong to
    users.add_member(c, team["bid"], f"newbie-{team['tag']}@example.com", "viewer")  # but can manage its team
    assert emails(team, "admin")[f"newbie-{team['tag']}@example.com"] == "viewer"


def test_app_roles_are_admin_only(team):
    with pytest.raises(users.TeamError, match="Admins only"):
        users.list_users(as_(team, "owner"))
    with pytest.raises(users.TeamError, match="Admins only"):
        users.set_app_role(as_(team, "owner"), team["owner"], "admin")
    everyone = {p["user_id"] for p in users.list_users(as_(team, "admin"))}
    assert {team["owner"], team["viewer"], team["admin"]} <= everyone
    users.set_app_role(as_(team, "admin"), team["viewer"], "admin")
    assert {p["user_id"]: p["app_role"] for p in users.list_users(as_(team, "admin"))}[team["viewer"]] == "admin"
    with pytest.raises(users.TeamError, match="your own app role"):
        users.set_app_role(as_(team, "admin"), team["admin"], "user")


# The Settings page ---------------------------------------------------------------------------------
def _settings_as(pg_url: str, user_id: str, email: str, root: str) -> None:
    import sys
    from types import SimpleNamespace
    sys.path.insert(0, root)
    import streamlit as st

    from frontend import session
    from frontend import theme as T
    from frontend.views import settings
    from services import auth
    from tests.db.test_app_db import HybridClient, register
    from tests.fake_supabase import FakeBackend

    if "_sb" not in st.session_state:
        backend = FakeBackend()
        register(backend, user_id, email)
        client = HybridClient(backend, pg_url)
        client.auth.sign_in_with_password({"email": email, "password": "correct-horse"})
        st.session_state._sb = client
        session._start(auth.load_account(client, SimpleNamespace(id=user_id, email=email, user_metadata={})))
    T.inject()
    settings.render()


def settings_page(t, who, select_business=True):
    email = f"{who}-{t['tag']}@example.com"
    at = AppTest.from_function(_settings_as, args=(t["url"], t[who], email, str(ROOT)), default_timeout=60)
    if select_business:
        at.session_state["business_id"] = t["bid"]
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


@pytest.fixture
def accounts_env(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://fake.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "sb_publishable_fake")


def test_settings_team_section_for_an_owner(team, accounts_env):
    at = settings_page(team, "owner")
    assert any("Team" in m.value for m in at.markdown)
    at.text_input(key="team_add_email").input(f"newbie-{team['tag']}@example.com")
    at.selectbox(key="team_add_role").select("manager")
    next(b for b in at.button if b.label == "Add to team").click().run()
    assert any("Added newbie" in s.value for s in at.success)
    assert emails(team)[f"newbie-{team['tag']}@example.com"] == "manager"
    at.selectbox(key=f"role_{team['viewer']}").select("manager").run()
    assert emails(team)[f"viewer-{team['tag']}@example.com"] == "manager"
    at.selectbox(key=f"role_{team['owner']}").select("viewer").run()  # the last owner can't step down
    assert any("at least one owner" in e.value for e in at.error)
    assert at.selectbox(key=f"role_{team['owner']}").value == "owner"  # and the picker is put back


def test_settings_team_section_is_read_only_for_a_viewer(team, accounts_env):
    at = settings_page(team, "viewer")
    assert not any(b.label == "Add to team" for b in at.button) and not any(b.label == "Remove" for b in at.button)
    assert any("manage the team can change it" in m.value for m in at.markdown)
    assert not any("Admin: all accounts" in m.value for m in at.markdown)


def test_settings_admin_section(team, accounts_env):
    at = settings_page(team, "admin")
    assert any("Admin: all accounts" in m.value for m in at.markdown)
    shown = at.dataframe[0].value
    assert f"owner-{team['tag']}@example.com" in set(shown["Email"]) and "App role" in shown.columns
    at.selectbox(key="admin_user").select(team["owner"])
    at.selectbox(key="admin_role").select("admin")
    next(b for b in at.button if b.label == "Save").click().run()
    assert any("App role set to Admin" in s.value for s in at.success)
