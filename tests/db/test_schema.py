"""The Supabase migrations on a real PostgreSQL: they apply cleanly, sign-up creates the business, and row-level
security keeps each business's data to its own members with the documented roles."""

from __future__ import annotations

import pytest

from tests.db.conftest import acting_as, new_user, psycopg

DENIED = (psycopg.errors.InsufficientPrivilege,)  # "permission denied" and "violates row-level security policy"


def business_of(db, uid) -> str:
    return db.execute("select business_id from public.business_members where user_id = %s", (uid,)).fetchone()[0]


def add_tx(conn, bid, tx_id, *, event="Payment", payment_id=None, net=10.0, when="2026-07-01 09:00:00-04"):
    conn.execute("""insert into core.transactions (business_id, transaction_id, payment_id, event_type, sold_at,
                    gross_sales, net_sales, fees) values (%s, %s, %s, %s, %s, %s, %s, %s)""",
                 (bid, tx_id, payment_id or f"P-{tx_id}", event, when, max(net, 0), net, -0.3 if net > 0 else 0))


@pytest.fixture
def two_cafes(db):
    """Two owners, each with their own business and one payment."""
    a, b = new_user(db, "Robin Park", "Elm Street Cafe"), new_user(db, "Sam Ortiz", "Maple Coffee")
    ba, bb = business_of(db, a), business_of(db, b)
    add_tx(db, ba, "A1", net=25.0)
    add_tx(db, bb, "B1", net=40.0)
    return {"a": a, "b": b, "ba": ba, "bb": bb}


# Structure --------------------------------------------------------------------------------------
def test_every_table_has_row_level_security(db):
    rows = db.execute("""select n.nspname || '.' || c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
                         where c.relkind = 'r' and n.nspname in ('public', 'raw', 'core') and not c.relrowsecurity""").fetchall()
    assert rows == []


def test_expected_objects_exist(db):
    tables = {r[0] for r in db.execute("""select table_schema || '.' || table_name from information_schema.tables
                                           where table_schema in ('public', 'raw', 'core', 'analytics')""")}
    assert {"public.businesses", "public.business_members", "public.profiles", "raw.upload_batches",
            "raw.rejected_rows", "core.transactions", "core.line_items", "core.expenses", "core.analyst_questions",
            "analytics.daily_sales", "analytics.monthly_pnl"} <= tables
    helpers = {r[0] for r in db.execute("""select n.nspname || '.' || p.proname from pg_proc p
                                            join pg_namespace n on n.oid = p.pronamespace where p.proname = 'is_member'""")}
    assert helpers == {"private.is_member"}  # moved out of the API-exposed public schema


# Sign-up ----------------------------------------------------------------------------------------
def test_sign_up_creates_profile_business_and_owner(db):
    uid = new_user(db, "  Robin Park ", "  Elm Street Cafe ")
    assert db.execute("select full_name from public.profiles where id = %s", (uid,)).fetchone() == ("Robin Park",)
    rows = db.execute("""select b.name, m.role from public.business_members m join public.businesses b using (business_id)
                         where m.user_id = %s""", (uid,)).fetchall()
    assert rows == [("Elm Street Cafe", "owner")]


def test_sign_up_without_business_name(db):
    uid = new_user(db, "Kai", business_name=None)
    assert db.execute("select count(*) from public.business_members where user_id = %s", (uid,)).fetchone() == (0,)
    with acting_as(db, uid) as c:  # they can create one later and become its owner
        c.execute("insert into public.businesses (name) values ('Kai''s Kitchen')")
        assert c.execute("select b.name, m.role from public.businesses b join public.business_members m "
                         "using (business_id)").fetchall() == [("Kai's Kitchen", "owner")]


# Isolation between businesses -------------------------------------------------------------------
def test_members_only_see_their_own_business(db, two_cafes):
    with acting_as(db, two_cafes["a"]) as c:
        assert c.execute("select name from public.businesses").fetchall() == [("Elm Street Cafe",)]
        assert c.execute("select transaction_id from core.transactions").fetchall() == [("A1",)]
        assert c.execute("select business_id, net_sales from analytics.daily_sales").fetchall() == \
            [(two_cafes["ba"], pytest.approx(25.0))]
        assert c.execute("select count(*) from public.business_members").fetchone() == (1,)


def test_cannot_write_into_another_business(db, two_cafes):
    with pytest.raises(DENIED):
        with acting_as(db, two_cafes["a"]) as c:
            add_tx(c, two_cafes["bb"], "SNEAKY")
    with acting_as(db, two_cafes["a"]) as c:  # updates/deletes of other businesses' rows silently match nothing
        assert c.execute("update core.transactions set net_sales = 0 where transaction_id = 'B1'").rowcount == 0
        assert c.execute("delete from core.transactions where transaction_id = 'B1'").rowcount == 0
    assert db.execute("select net_sales from core.transactions where transaction_id = 'B1'").fetchone()[0] == 40


def test_signed_out_users_can_read_nothing(db, two_cafes):
    for sql in ("select * from public.businesses", "select * from core.transactions",
                "select * from analytics.daily_sales", "select * from raw.upload_batches"):
        with pytest.raises(DENIED):
            with acting_as(db, None) as c:
                c.execute(sql)


# Roles ------------------------------------------------------------------------------------------
@pytest.fixture
def team(db, two_cafes):
    """Owner A adds a manager and a viewer to business A."""
    mgr, viewer = new_user(db, "Mo", None), new_user(db, "Vi", None)
    with acting_as(db, two_cafes["a"]) as c:
        c.execute("insert into public.business_members (business_id, user_id, role) values (%s, %s, 'manager'), "
                  "(%s, %s, 'viewer')", (two_cafes["ba"], mgr, two_cafes["ba"], viewer))
    return {**two_cafes, "mgr": mgr, "viewer": viewer}


def test_viewer_uploads_sales_but_cannot_edit_expenses(db, team):
    with acting_as(db, team["viewer"]) as c:
        assert c.execute("select transaction_id from core.transactions").fetchall() == [("A1",)]
        add_tx(c, team["ba"], "V1")  # everyone at a location may upload sales data
    with pytest.raises(DENIED):
        with acting_as(db, team["viewer"]) as c:
            c.execute("insert into core.expenses (business_id, incurred_on, amount) values (%s, '2026-07-01', 1)",
                      (team["ba"],))
    with acting_as(db, team["viewer"]) as c:  # nor anything at a business they aren't in
        assert c.execute("update core.transactions set net_sales = 0 where business_id <> %s",
                         (team["ba"],)).rowcount == 0


def test_manager_writes_data_but_cannot_manage_the_team(db, team):
    with acting_as(db, team["mgr"]) as c:
        add_tx(c, team["ba"], "M1")
        c.execute("insert into core.expenses (business_id, incurred_on, amount) values (%s, '2026-07-01', 100)",
                  (team["ba"],))
    outsider = new_user(db, "Out", None)
    with pytest.raises(DENIED):
        with acting_as(db, team["mgr"]) as c:
            c.execute("insert into public.business_members (business_id, user_id, role) values (%s, %s, 'viewer')",
                      (team["ba"], outsider))
    with acting_as(db, team["mgr"]) as c:  # can't promote themselves either
        assert c.execute("update public.business_members set role = 'owner' where user_id = %s",
                         (team["mgr"],)).rowcount == 0


def test_viewers_log_their_own_questions_only(db, team):
    with acting_as(db, team["viewer"]) as c:
        c.execute("insert into core.analyst_questions (business_id, question) values (%s, 'Why was July slow?')",
                  (team["ba"],))
        assert c.execute("select asked_by from core.analyst_questions").fetchone()[0] == __import__("uuid").UUID(team["viewer"])
    with pytest.raises(DENIED):
        with acting_as(db, team["viewer"]) as c:
            c.execute("insert into core.analyst_questions (business_id, question, asked_by) values (%s, 'x', %s)",
                      (team["ba"], team["a"]))


def test_only_owners_update_or_delete_the_business(db, team):
    with acting_as(db, team["mgr"]) as c:
        assert c.execute("update public.businesses set name = 'Renamed'").rowcount == 0
    with acting_as(db, team["a"]) as c:
        assert c.execute("update public.businesses set name = 'Elm St Cafe'").rowcount == 1


def test_truncate_is_never_allowed(db, team):
    with pytest.raises(DENIED):
        with acting_as(db, team["a"]) as c:
            c.execute("truncate core.transactions")


def test_membership_helper_is_not_callable_when_signed_out(db, team):
    with pytest.raises(DENIED):
        with acting_as(db, None) as c:
            c.execute("select private.is_member(%s)", (team["ba"],))


# Data rules -------------------------------------------------------------------------------------
def test_refunds_link_to_their_payment(db, two_cafes):
    ba = two_cafes["ba"]
    with acting_as(db, two_cafes["a"]) as c:
        add_tx(c, ba, "R1", event="Refund", payment_id="P-A1", net=-25.0, when="2026-07-02 10:00:00-04")
        add_tx(c, ba, "R2", event="Refund", payment_id="P-UNKNOWN", net=-5.0,  # original not loaded (yet)
               when="2026-07-02 11:00:00-04")
        assert c.execute("select core.link_refunds(%s)", (ba,)).fetchone() == (1,)
        assert c.execute("select transaction_id, refunded_payment_id from core.transactions where event_type = 'Refund' "
                         "order by 1").fetchall() == [("R1", "P-A1"), ("R2", None)]
        daily = c.execute("select day::text, transactions, net_sales, refunds from analytics.daily_sales "
                          "order by day").fetchall()
        assert [(d, t, float(n), float(r)) for d, t, n, r in daily] == [("2026-07-01", 1, 25.0, 0.0),
                                                                       ("2026-07-02", 0, -30.0, 30.0)]


@pytest.mark.parametrize("sql, err", [
    ("insert into core.expenses (business_id, incurred_on, amount) values (%(b)s, '2026-07-01', -5)", "check"),
    ("insert into core.expenses (business_id, incurred_on, amount, status) values (%(b)s, '2026-07-01', 5, "
     "'Document-backed')", "check"),
    ("insert into core.expenses (business_id, incurred_on, ends_on, amount) values (%(b)s, '2026-07-02', "
     "'2026-07-01', 5)", "check"),
    ("insert into core.transactions (business_id, transaction_id, event_type, sold_at) values (%(b)s, 'X', "
     "'Sale', now())", "check"),
    ("insert into public.business_members (business_id, user_id, role) values (%(b)s, %(u)s, 'admin')", "check"),
])
def test_constraints(db, two_cafes, sql, err):
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(sql, {"b": two_cafes["ba"], "u": two_cafes["b"]})


def test_monthly_pnl_combines_sales_and_expenses(db, two_cafes):
    ba = two_cafes["ba"]
    db.execute("insert into core.expenses (business_id, incurred_on, frequency, amount) values "
               "(%s, '2026-07-10', 'One-time', 100)", (ba,))
    with acting_as(db, two_cafes["a"]) as c:
        row = c.execute("select month::text, net_sales, processing_fees, operating_expenses, profit "
                        "from analytics.monthly_pnl where month = '2026-07-01'").fetchone()
    assert [row[0], *map(float, row[1:])] == ["2026-07-01", 25.0, 0.3, 100.0, -75.3]
