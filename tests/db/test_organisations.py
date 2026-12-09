"""Organisations, locations and per-person permissions (migration 20261209000000_organisations.sql)."""

from __future__ import annotations

import pytest

from tests.db.conftest import acting_as, new_user, psycopg
from tests.db.test_roles import _try
from tests.db.test_schema import add_tx, business_of

ALL = ["edit_expenses", "manage_team", "use_analyst", "view_pnl"]


def _member(db, bid, uid, role, permissions=None):
    if permissions is None:
        db.execute("insert into public.business_members (business_id, user_id, role) values (%s, %s, %s)",
                   (bid, uid, role))
    else:
        db.execute("insert into public.business_members (business_id, user_id, role, permissions) "
                   "values (%s, %s, %s, %s)", (bid, uid, role, permissions))


def _org_of(db, bid):
    return db.execute("select org_id from public.businesses where business_id = %s", (bid,)).fetchone()[0]


@pytest.fixture
def org(db):
    """An organisation with two locations (Downtown, Campus): an org owner, an org admin, a Downtown manager and
    viewer, and someone in another organisation."""
    owner = new_user(db, "Olive Owner", "Downtown", email="olive@org.example")
    downtown = str(business_of(db, owner))
    oid = str(_org_of(db, downtown))
    with acting_as(db, owner) as c:
        campus = c.execute("insert into public.businesses (name, created_by, org_id) values ('Campus', %s, %s) "
                           "returning business_id", (owner, oid)).fetchone()[0]
    campus = str(campus)
    people = {"owner": owner}
    people["admin"] = new_user(db, "Ada Admin", None, email="ada@org.example")
    db.execute("insert into public.org_members (org_id, user_id, role) values (%s, %s, 'admin')", (oid, people["admin"]))
    for role in ("manager", "viewer"):
        people[role] = new_user(db, role.title(), None, email=f"{role}@org.example")
        _member(db, downtown, people[role], role)
    people["outsider"] = new_user(db, "Out Sider", "Elsewhere", email="out@else.example")
    new_user(db, "Newbie", None, email="newbie@org.example")
    for bid in (downtown, campus):
        add_tx(db, bid, f"T-{bid[:4]}")
        db.execute("insert into core.expenses (business_id, incurred_on, amount) values (%s, current_date, 9)", (bid,))
    return {"org": oid, "downtown": downtown, "campus": campus, **people}


# Organisations -------------------------------------------------------------------------------------
def test_sign_up_makes_an_organisation_you_own(db):
    uid = new_user(db, "Sam", "Sam's Bakery")
    with acting_as(db, uid) as c:
        assert c.execute("select name, my_role, locations from core.my_organisations()").fetchall() == \
            [("Sam's Bakery", "owner", 1)]


def test_every_location_has_an_organisation(db, org):
    assert db.execute("select count(*) from public.businesses where org_id is null").fetchone() == (0,)
    assert db.execute("select count(*) from public.businesses where org_id = %s", (org["org"],)).fetchone() == (2,)


def test_joining_a_location_joins_its_organisation(db, org):
    assert db.execute("select role from public.org_members where org_id = %s and user_id = %s",
                      (org["org"], org["viewer"])).fetchone() == ("member",)


@pytest.mark.parametrize("who, sees", [("owner", 2), ("admin", 2), ("manager", 1), ("viewer", 1), ("outsider", 0)])
def test_org_owners_and_admins_see_every_location(db, org, who, sees):
    with acting_as(db, org[who]) as c:
        n = c.execute("select count(distinct business_id) from core.transactions where business_id in (%s, %s)",
                      (org["downtown"], org["campus"])).fetchone()[0]
    assert n == sees


def test_org_admins_run_locations_but_only_owners_delete_them(db, org):
    with acting_as(db, org["admin"]) as c:
        assert c.execute("update public.businesses set name = 'Campus Store' where business_id = %s",
                         (org["campus"],)).rowcount == 1
        c.execute("insert into core.expenses (business_id, incurred_on, amount) values (%s, current_date, 1)",
                  (org["campus"],))
        assert c.execute("delete from public.businesses where business_id = %s", (org["campus"],)).rowcount == 0
    with acting_as(db, org["owner"]) as c:
        assert c.execute("delete from public.businesses where business_id = %s", (org["campus"],)).rowcount == 1


@pytest.mark.parametrize("who, allowed", [("owner", 1), ("admin", 1), ("manager", 0), ("outsider", 0)])
def test_adding_a_location_to_an_organisation(db, org, who, allowed):
    assert _try(db, org[who], lambda c: c.execute(
        "insert into public.businesses (name, created_by, org_id) values ('New', %s, %s)",
        (org[who], org["org"])).rowcount) == bool(allowed)


def test_locations_cant_be_moved_by_updating_them(db, org):
    other = _org_of(db, business_of(db, org["outsider"]))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with acting_as(db, org["owner"]) as c:
            c.execute("update public.businesses set org_id = %s where business_id = %s", (other, org["campus"]))


def test_moving_a_location_needs_an_owner_of_both(db, org):
    other_bid = business_of(db, org["outsider"])
    other = _org_of(db, other_bid)
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="owner of both"):
        with acting_as(db, org["owner"]) as c:
            c.execute("select core.move_location(%s, %s)", (org["campus"], other))
    db.execute("insert into public.org_members (org_id, user_id, role) values (%s, %s, 'owner')", (other, org["owner"]))
    with acting_as(db, org["owner"]) as c:
        c.execute("select core.move_location(%s, %s)", (org["campus"], other))
    assert _org_of(db, org["campus"]) == other


# Organisation people -------------------------------------------------------------------------------
def test_org_people_lists_access_at_each_location(db, org):
    with acting_as(db, org["admin"]) as c:
        rows = {r[1]: r for r in c.execute("select * from core.org_people(%s)", (org["org"],))}
    assert rows["olive@org.example"][3] == "owner" and rows["ada@org.example"][3] == "admin"
    assert rows["viewer@org.example"][4] == [{"business_id": org["downtown"], "name": "Downtown", "role": "viewer",
                                              "permissions": ["use_analyst", "view_pnl"]}]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with acting_as(db, org["manager"]) as c:
            c.execute("select * from core.org_people(%s)", (org["org"],))


def test_org_add_member_and_admin_limits(db, org):
    with acting_as(db, org["admin"]) as c:
        c.execute("select core.org_add_member(%s, ' NEWBIE@org.example', 'member')", (org["org"],))
    with pytest.raises(psycopg.Error, match="already in the organisation"):
        with acting_as(db, org["admin"]) as c:
            c.execute("select core.org_add_member(%s, 'newbie@org.example', 'member')", (org["org"],))
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="Only organisation owners"):
        with acting_as(db, org["admin"]) as c:  # admins can't make owners
            c.execute("update public.org_members set role = 'owner' where org_id = %s and user_id = %s",
                      (org["org"], org["manager"]))
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="Only organisation owners"):
        with acting_as(db, org["admin"]) as c:  # or remove them
            c.execute("delete from public.org_members where org_id = %s and user_id = %s", (org["org"], org["owner"]))
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="your own organisation role"):
        with acting_as(db, org["admin"]) as c:
            c.execute("update public.org_members set role = 'member' where org_id = %s and user_id = %s",
                      (org["org"], org["admin"]))


def test_last_org_owner_stays(db, org):
    with pytest.raises(psycopg.errors.RaiseException, match="at least one owner"):
        with acting_as(db, org["owner"]) as c:
            c.execute("delete from public.org_members where org_id = %s and user_id = %s", (org["org"], org["owner"]))


def test_leaving_the_organisation_leaves_its_locations(db, org):
    with acting_as(db, org["admin"]) as c:
        c.execute("delete from public.org_members where org_id = %s and user_id = %s", (org["org"], org["manager"]))
    assert db.execute("select count(*) from public.business_members where user_id = %s",
                      (org["manager"],)).fetchone() == (0,)


# Permissions ---------------------------------------------------------------------------------------
def test_roles_bring_presets_and_owners_always_have_everything(db, org):
    def perms(uid):
        return db.execute("select permissions from public.business_members where business_id = %s and user_id = %s",
                          (org["downtown"], uid)).fetchone()[0]
    assert perms(org["manager"]) == ["edit_expenses", "use_analyst", "view_pnl"]
    with acting_as(db, org["owner"]) as c:
        c.execute("update public.business_members set role = 'viewer' where user_id = %s", (org["manager"],))
        assert perms(org["manager"]) == ["use_analyst", "view_pnl"]
        c.execute("update public.business_members set permissions = '{view_pnl}' where user_id = %s", (org["viewer"],))
        assert perms(org["viewer"]) == ["view_pnl"]
        c.execute("update public.business_members set role = 'owner', permissions = '{}' where user_id = %s",
                  (org["viewer"],))
        assert perms(org["viewer"]) == ALL
    with pytest.raises(psycopg.errors.CheckViolation):
        with acting_as(db, org["owner"]) as c:
            c.execute("update public.business_members set permissions = '{fly}' where user_id = %s", (org["manager"],))


SWITCHES = {
    #               switch           what it allows
    "view_pnl":      lambda c, x: c.execute("select count(*) from core.expenses where business_id = %s", (x["downtown"],)).fetchone()[0] > 0,
    "edit_expenses": lambda c, x: c.execute("insert into core.expenses (business_id, incurred_on, amount) values (%s, current_date, 2)", (x["downtown"],)).rowcount,
    "use_analyst":   lambda c, x: c.execute("insert into core.analyst_questions (business_id, question) values (%s, 'q')", (x["downtown"],)).rowcount,
    "manage_team":   lambda c, x: c.execute("select core.add_member_by_email(%s, 'newbie@org.example', 'viewer')", (x["downtown"],)).fetchone()[0],
}


@pytest.mark.parametrize("switch", list(SWITCHES))
def test_each_switch_turns_one_thing_on(db, org, switch):
    x = org
    db.execute("update public.business_members set permissions = '{}' where user_id = %s", (x["viewer"],))
    assert not _try(db, x["viewer"], lambda c: SWITCHES[switch](c, x))
    db.execute("update public.business_members set permissions = %s where user_id = %s", ([switch], x["viewer"]))
    assert _try(db, x["viewer"], lambda c: SWITCHES[switch](c, x))
    # with no switches at all they still read and upload sales data
    db.execute("update public.business_members set permissions = '{}' where user_id = %s", (x["viewer"],))
    with acting_as(db, x["viewer"]) as c:
        assert c.execute("select count(*) from core.transactions where business_id = %s", (x["downtown"],)).fetchone()[0] == 1
        add_tx(c, x["downtown"], "by-viewer")


def test_receipts_follow_the_switches(db, org):
    path = f"{org['downtown']}/r.pdf"
    db.execute("insert into storage.objects (bucket_id, name) values ('receipts', %s)", (path,))
    db.execute("update public.business_members set permissions = '{}' where user_id = %s", (org["viewer"],))
    with acting_as(db, org["viewer"]) as c:
        assert c.execute("select count(*) from storage.objects").fetchone() == (0,)
    db.execute("update public.business_members set permissions = '{view_pnl,edit_expenses}' where user_id = %s",
               (org["viewer"],))
    with acting_as(db, org["viewer"]) as c:
        assert c.execute("select count(*) from storage.objects").fetchone() == (1,)
        c.execute("insert into storage.objects (bucket_id, name) values ('receipts', %s)", (f"{org['downtown']}/s.pdf",))


# Team managers who aren't owners -------------------------------------------------------------------
@pytest.fixture
def lead(db, org):
    """The manager, given manage_team at Downtown."""
    db.execute("update public.business_members set permissions = permissions || '{manage_team}' "
               "where user_id = %s", (org["manager"],))
    return org


def test_team_lead_adds_and_adjusts_people(db, lead):
    with acting_as(db, lead["manager"]) as c:
        c.execute("select core.add_member_by_email(%s, 'newbie@org.example', 'viewer')", (lead["downtown"],))
        assert c.execute("update public.business_members set permissions = '{edit_expenses}' "
                         "where user_id = %s", (lead["viewer"],)).rowcount == 1
        assert c.execute("delete from public.business_members where user_id = %s", (lead["viewer"],)).rowcount == 1


@pytest.mark.parametrize("sql, err", [
    ("update public.business_members set role = 'owner' where user_id = %(viewer)s", "make someone an owner"),
    ("update public.business_members set role = 'viewer' where user_id = %(owner)s and business_id = %(downtown)s",
     "change or remove an owner"),
    ("delete from public.business_members where user_id = %(owner)s and business_id = %(downtown)s",
     "change or remove an owner"),
    ("update public.business_members set permissions = '{view_pnl}' where user_id = %(manager)s", "your own access"),
    ("update public.business_members set permissions = '{edit_expenses,manage_team,view_pnl,use_analyst}' "
     "where user_id = %(viewer)s and false", None),
])
def test_team_lead_limits(db, lead, sql, err):
    if err is None:  # a statement that changes nothing is fine
        with acting_as(db, lead["manager"]) as c:
            c.execute(sql, lead)
        return
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match=err):
        with acting_as(db, lead["manager"]) as c:
            c.execute(sql, lead)


def test_team_lead_only_gives_permissions_they_have(db, lead):
    db.execute("update public.business_members set permissions = '{manage_team,view_pnl}' where user_id = %s",
               (lead["manager"],))
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="permissions you have yourself"):
        with acting_as(db, lead["manager"]) as c:
            c.execute("update public.business_members set permissions = '{edit_expenses}' where user_id = %s",
                      (lead["viewer"],))


def test_team_lead_cannot_manage_other_locations(db, lead):
    other = new_user(db, "C", None, email="c@org.example")
    _member(db, lead["campus"], other, "viewer")
    with acting_as(db, lead["manager"]) as c:
        assert c.execute("delete from public.business_members where user_id = %s", (other,)).rowcount == 0


# What the app asks: my access --------------------------------------------------------------------
def test_my_access(db, org):
    with acting_as(db, org["admin"]) as c:
        rows = {r[1]: (r[4], r[5], r[6]) for r in c.execute("select * from core.my_access()")}
    assert rows == {"Campus": ("admin", "owner", ALL), "Downtown": ("admin", "owner", ALL)}
    with acting_as(db, org["viewer"]) as c:
        assert [(r[1], r[4], r[5], r[6]) for r in c.execute("select * from core.my_access()")] == \
            [("Downtown", "member", "viewer", ["use_analyst", "view_pnl"])]
