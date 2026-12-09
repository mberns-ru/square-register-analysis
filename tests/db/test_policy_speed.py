"""Row-level security must check membership once per query, not once per row: a per-row check made loading a
business's data slow enough to time out on Supabase (see migration 20261208000000_faster_reads)."""

from __future__ import annotations

import pytest

from tests.db.conftest import acting_as, new_user

TABLES = ["core.transactions", "core.line_items", "core.expenses", "core.customers", "raw.upload_batches",
          "raw.transaction_rows", "raw.item_rows", "raw.rejected_rows", "core.analyst_questions"]


@pytest.mark.parametrize("table", TABLES)
def test_reads_check_membership_once(db, table):
    uid = new_user(db)
    with acting_as(db, uid) as c:
        plan = "\n".join(r[0] for r in c.execute(f"explain (verbose) select * from {table}").fetchall())
    assert "is_member" not in plan and "my_businesses" in plan, plan


def test_policies_no_longer_call_the_per_row_check(db):
    rows = db.execute("""select schemaname || '.' || tablename, policyname from pg_policies
                         where (qual ilike '%is_member%' or with_check ilike '%is_member%')
                           and (schemaname in ('core', 'raw'))""").fetchall()
    assert rows == []
