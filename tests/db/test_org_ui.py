"""The Settings page's Your account, Team switches and Organisation sections in the running app (signed-in
session, real database through PostgREST)."""

from __future__ import annotations

import pytest

from models import auth_admin
from tests.db.test_orgs_api import FakeCreator
from tests.db.test_team import accounts_env, emails, settings_page, team  # noqa: F401  (fixtures)


def _perms(committed, bid, uid):
    return committed.execute("select permissions from public.business_members where business_id = %s and user_id = %s",
                             (bid, uid)).fetchone()[0]


@pytest.fixture
def creator(monkeypatch, committed):
    c = FakeCreator(committed)
    monkeypatch.setattr(auth_admin, "from_settings", lambda: c)
    return c


def _click(at, label):
    return next(b for b in at.button if b.label == label).click().run()


def test_owner_switches_a_viewers_permissions(team, accounts_env, committed):  # noqa: F811
    at = settings_page(team, "owner")
    pills = at.pills(key=f"perms_{team['viewer']}")
    assert sorted(pills.value) == ["use_analyst", "view_pnl"]
    pills.set_value(["view_pnl", "edit_expenses"]).run()
    assert not at.exception
    assert any("Permissions saved" in s.value for s in at.success)
    assert _perms(committed, team["bid"], team["viewer"]) == ["edit_expenses", "view_pnl"]
    # a new role brings its preset back
    at.selectbox(key=f"role_{team['viewer']}").select("manager").run()
    assert _perms(committed, team["bid"], team["viewer"]) == ["edit_expenses", "use_analyst", "view_pnl"]
    assert sorted(at.pills(key=f"perms_{team['viewer']}").value) == ["edit_expenses", "use_analyst", "view_pnl"]
    assert at.pills(key=f"perms_{team['owner']}").disabled  # owners always have everything


def test_viewer_sees_switches_read_only_and_no_organisation_section(team, accounts_env):  # noqa: F811
    at = settings_page(team, "viewer")
    assert not at.pills and not any("Organisation" == m.value for m in at.markdown)
    assert not any(b.label == "Add person" for b in at.button)
    assert any("See profit &amp; loss" in m.value or "See profit & loss" in m.value for m in at.markdown)


def test_owner_creates_an_account_and_sees_the_temporary_password(team, accounts_env, committed, creator):  # noqa: F811
    at = settings_page(team, "owner")
    assert any("Organisation" in m.value for m in at.markdown)
    email = f"hire-{team['tag']}@example.com"
    at.text_input(key="new_email").input(email)
    at.text_input(key="new_name").input("Hana Hire")
    at.checkbox(key=f"new_loc_{team['bid']}").check()
    at.selectbox(key=f"new_role_{team['bid']}").select("manager")
    _click(at, "Add person")
    assert not at.exception, [e.value for e in at.exception]
    assert any("Account created for" in s.value for s in at.success), [e.value for e in at.error]
    (code,) = [c.value for c in at.code if len(c.value) == 14]
    assert code.isalnum()
    assert emails(team)[email] == "manager" and creator.calls == [email]
    assert creator.invites[0]["invited_by"] and creator.confirmations[0][0] == email  # the invite email went out
    assert any("emailed them a confirmation link" in c.value for c in at.caption)
    assert at.text_input(key="new_email").value == ""  # the form is cleared
    at.run()  # a rerun (e.g. a background refresh) must not wipe the password before it's copied
    assert [c for c in at.code if c.value == code]
    _click(at, "Done, I've saved it")
    assert not [c for c in at.code if c.value == code]  # gone once dismissed


def test_adding_someone_who_already_has_an_account(team, accounts_env, creator):  # noqa: F811
    at = settings_page(team, "owner")
    at.text_input(key="new_email").input(f"newbie-{team['tag']}@example.com")
    at.checkbox(key=f"new_loc_{team['bid']}").check()
    _click(at, "Add person")
    assert any("already had an account" in s.value for s in at.success)
    assert emails(team)[f"newbie-{team['tag']}@example.com"] == "viewer"


def test_without_a_secret_key_existing_accounts_are_still_added(team, accounts_env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(auth_admin, "from_settings", lambda: None)
    at = settings_page(team, "owner")
    at.text_input(key="new_email").input(f"nobody-{team['tag']}@example.com")
    _click(at, "Add person")
    assert any("SUPABASE_SERVICE_ROLE_KEY" in e.value for e in at.error)
    at.text_input(key="new_email").input(f"newbie-{team['tag']}@example.com")
    _click(at, "Add person")
    assert any("they already had an account" in s.value for s in at.success)


def test_org_roles_locations_and_rename(team, accounts_env, committed):  # noqa: F811
    at = settings_page(team, "owner")
    at.selectbox(key=f"orgrole_{team['manager']}").select("admin").run()
    assert any("Organisation role changed to Admin" in s.value for s in at.success)
    at.text_input(key="new_location").input(f"Campus {team['tag']}")
    _click(at, "Add location")
    assert any("Location Campus" in s.value for s in at.success), [e.value for e in at.error]
    org = committed.execute("select org_id from public.businesses where business_id = %s", (team["bid"],)).fetchone()[0]
    assert committed.execute("select count(*) from public.businesses where org_id = %s", (org,)).fetchone() == (2,)
    at.text_input(key="org_name").input(f"Olive's Cafes {team['tag']}")
    _click(at, "Rename")
    assert committed.execute("select name from public.organisations where org_id = %s",
                             (org,)).fetchone()[0] == f"Olive's Cafes {team['tag']}"
    # the viewer is added to the new location from their row
    new_bid = committed.execute("select business_id from public.businesses where org_id = %s and business_id <> %s",
                                (org, team["bid"])).fetchone()[0]
    at.selectbox(key=f"give_loc_{team['viewer']}").select(str(new_bid))
    _click(at, "Add")
    assert committed.execute("select role from public.business_members where business_id = %s and user_id = %s",
                             (new_bid, team["viewer"])).fetchone() == ("viewer",)


def test_change_password_section(team, accounts_env):  # noqa: F811
    at = settings_page(team, "viewer")
    at.text_input(key="pw_new").input("short")
    at.text_input(key="pw_confirm").input("short")
    _click(at, "Change password")
    assert any("at least" in e.value for e in at.error)
    at.text_input(key="pw_new").input("a-better-password")
    at.text_input(key="pw_confirm").input("a-better-password")
    _click(at, "Change password")
    assert any("Password changed" in s.value for s in at.success)
