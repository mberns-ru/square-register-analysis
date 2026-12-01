"""Roles in the database: the full permission matrix (every action x every role), plus the safeguards around
app roles, the last owner and team management."""

from __future__ import annotations

import uuid

import pytest

from tests.db.conftest import acting_as, new_user, psycopg
from tests.db.test_schema import add_tx, business_of

ROLES = ["owner", "manager", "viewer", "admin", "outsider"]


@pytest.fixture
def cafe(db):
    """Business A with an owner, a manager and a viewer; an app admin; an outsider with their own business."""
    owner = new_user(db, "Olive Owner", "Cafe A", email="owner@a.example")
    bid = business_of(db, owner)
    people = {"owner": owner}
    for role in ("manager", "viewer"):
        uid = new_user(db, role.title(), None, email=f"{role}@a.example")
        db.execute("insert into public.business_members (business_id, user_id, role) values (%s, %s, %s)",
                   (bid, uid, role))
        people[role] = uid
    people["admin"] = new_user(db, "Ada Admin", None, email="admin@example.com")
    db.execute("update public.profiles set app_role = 'admin' where id = %s", (people["admin"],))
    people["outsider"] = new_user(db, "Out Sider", "Cafe B", email="out@b.example")
    add_tx(db, bid, "A1", net=20.0)
    new_user(db, "Newbie", None, email="newbie@example.com")
    return {"bid": bid, **people}


def _try(db, uid, fn) -> bool:
    """Run fn as uid. Allowed = no error and it actually did something (RLS hides rows instead of erroring)."""
    try:
        with acting_as(db, uid) as c:
            return bool(fn(c))
    except psycopg.Error:
        return False


def rowcount(cur):
    return cur.rowcount > 0


ACTIONS = {
    #                 who may (in the matrix order: owner, manager, viewer, admin, outsider)
    "read sales":       ((1, 1, 1, 1, 0), lambda c, x: c.execute("select count(*) from core.transactions where business_id = %s", (x["bid"],)).fetchone()[0] > 0),
    "read daily view":  ((1, 1, 1, 1, 0), lambda c, x: c.execute("select count(*) from analytics.daily_sales where business_id = %s", (x["bid"],)).fetchone()[0] > 0),
    "upload sales":     ((1, 1, 0, 0, 0), lambda c, x: rowcount(c.execute("insert into core.transactions (business_id, transaction_id, event_type, sold_at) values (%s, %s, 'Payment', now())", (x["bid"], uuid.uuid4().hex)))),
    "edit expenses":    ((1, 1, 0, 0, 0), lambda c, x: rowcount(c.execute("insert into core.expenses (business_id, incurred_on, amount) values (%s, current_date, 5)", (x["bid"],)))),
    "log a question":   ((1, 1, 1, 1, 0), lambda c, x: rowcount(c.execute("insert into core.analyst_questions (business_id, question) values (%s, 'q')", (x["bid"],)))),
    "see the team":     ((1, 1, 1, 1, 0), lambda c, x: len(c.execute("select * from core.team(%s)", (x["bid"],)).fetchall()) == 3),
    "add a teammate":   ((1, 0, 0, 1, 0), lambda c, x: c.execute("select core.add_member_by_email(%s, 'newbie@example.com', 'viewer')", (x["bid"],)).fetchone()[0]),
    "change a role":    ((1, 0, 0, 1, 0), lambda c, x: rowcount(c.execute("update public.business_members set role = 'manager' where business_id = %s and user_id = %s", (x["bid"], x["viewer"])))),
    "remove a member":  ((1, 0, 0, 1, 0), lambda c, x: rowcount(c.execute("delete from public.business_members where business_id = %s and user_id = %s", (x["bid"], x["viewer"])))),
    "rename business":  ((1, 0, 0, 0, 0), lambda c, x: rowcount(c.execute("update public.businesses set name = 'Renamed' where business_id = %s", (x["bid"],)))),
    "delete business":  ((1, 0, 0, 0, 0), lambda c, x: rowcount(c.execute("delete from public.businesses where business_id = %s", (x["bid"],)))),
    "list all users":   ((0, 0, 0, 1, 0), lambda c, x: len(c.execute("select * from core.admin_users()").fetchall()) >= 6),
    "make someone admin": ((0, 0, 0, 1, 0), lambda c, x: c.execute("select core.set_app_role(%s, 'admin')", (x["viewer"],)) is not None),
}


@pytest.mark.parametrize("action", list(ACTIONS))
@pytest.mark.parametrize("role", ROLES)
def test_permission_matrix(db, cafe, action, role):
    expected, fn = ACTIONS[action]
    allowed = _try(db, cafe[role], lambda c: fn(c, cafe))
    assert allowed == bool(expected[ROLES.index(role)]), f"{role} {'should' if expected[ROLES.index(role)] else 'should not'} be able to {action}"


# App roles ----------------------------------------------------------------------------------------
def test_users_cannot_make_themselves_admin(db, cafe):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with acting_as(db, cafe["viewer"]) as c:
            c.execute("update public.profiles set app_role = 'admin' where id = %s", (cafe["viewer"],))
    with acting_as(db, cafe["viewer"]) as c:  # renaming yourself is still fine
        assert c.execute("update public.profiles set full_name = 'Vi' where id = %s", (cafe["viewer"],)).rowcount == 1
    assert db.execute("select app_role from public.profiles where id = %s", (cafe["viewer"],)).fetchone() == ("user",)


def test_admins_cannot_change_their_own_app_role(db, cafe):
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="your own app role"):
        with acting_as(db, cafe["admin"]) as c:
            c.execute("select core.set_app_role(%s, 'user')", (cafe["admin"],))


def test_admin_reads_every_business_but_isnt_a_member(db, cafe):
    with acting_as(db, cafe["admin"]) as c:
        assert {r[0] for r in c.execute("select name from public.businesses")} >= {"Cafe A", "Cafe B"}
        assert c.execute("select count(*) from public.business_members where user_id = %s", (cafe["admin"],)).fetchone() == (0,)


# The last owner ------------------------------------------------------------------------------------
def test_last_owner_cannot_leave_or_be_demoted(db, cafe):
    for sql in ("delete from public.business_members where user_id = %(o)s and business_id = %(b)s",
                "update public.business_members set role = 'viewer' where user_id = %(o)s and business_id = %(b)s"):
        with pytest.raises(psycopg.errors.RaiseException, match="at least one owner"):
            with acting_as(db, cafe["owner"]) as c:
                c.execute(sql, {"o": cafe["owner"], "b": cafe["bid"]})
    with acting_as(db, cafe["owner"]) as c:  # once someone else is an owner, stepping down works
        c.execute("update public.business_members set role = 'owner' where user_id = %s", (cafe["manager"],))
        assert c.execute("update public.business_members set role = 'viewer' where user_id = %s and business_id = %s",
                         (cafe["owner"], cafe["bid"])).rowcount == 1


def test_deleting_the_business_or_the_account_still_works(db, cafe):
    with acting_as(db, cafe["owner"]) as c:
        assert c.execute("delete from public.businesses where business_id = %s", (cafe["bid"],)).rowcount == 1
    assert db.execute("select count(*) from public.business_members where business_id = %s", (cafe["bid"],)).fetchone() == (0,)
    other = new_user(db, "Solo", "Solo Cafe")  # deleting a sole owner's account removes their membership
    db.execute("delete from auth.users where id = %s", (other,))


# Adding by email -----------------------------------------------------------------------------------
@pytest.mark.parametrize("email, role, err", [
    ("nobody@example.com", "viewer", "No account uses that email"),
    ("manager@a.example", "viewer", "already on the team"),
    ("newbie@example.com", "admin", "Role must be owner, manager or viewer"),
])
def test_add_by_email_errors(db, cafe, email, role, err):
    with pytest.raises(psycopg.Error, match=err):
        with acting_as(db, cafe["owner"]) as c:
            c.execute("select core.add_member_by_email(%s, %s, %s)", (cafe["bid"], email, role))


def test_add_by_email_ignores_case_and_spaces(db, cafe):
    with acting_as(db, cafe["owner"]) as c:
        c.execute("select core.add_member_by_email(%s, '  NEWBIE@Example.com ', 'manager')", (cafe["bid"],))
        team = c.execute("select email, role from core.team(%s)", (cafe["bid"],)).fetchall()
    assert ("newbie@example.com", "manager") in team and len(team) == 4
    assert team[0][1] == "owner"  # owners first
