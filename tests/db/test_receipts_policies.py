"""Who may view, add and delete receipt files: the storage.objects rules from the receipts migration."""

from __future__ import annotations

import pytest

from tests.db.conftest import acting_as, new_user, psycopg
from tests.db.test_roles import _try, cafe  # noqa: F401  (fixture: owner, manager, viewer, admin, outsider)


def test_bucket_is_private_with_limits(db):
    row = db.execute("select public, file_size_limit, allowed_mime_types from storage.buckets where id = 'receipts'").fetchone()
    assert row == (False, 10 * 1024 * 1024, ["image/png", "image/jpeg", "image/webp", "application/pdf"])


ROLES = ["owner", "manager", "viewer", "admin", "outsider"]


@pytest.mark.parametrize("role, view, add, delete", [
    ("owner", 1, 1, 1), ("manager", 1, 1, 1), ("viewer", 1, 0, 0), ("admin", 1, 0, 0), ("outsider", 0, 0, 0),
])
def test_receipt_permissions(db, cafe, role, view, add, delete):  # noqa: F811
    bid = cafe["bid"]
    db.execute("insert into storage.objects (bucket_id, name) values ('receipts', %s)", (f"{bid}/existing.pdf",))
    who = cafe[role]
    assert _try(db, who, lambda c: c.execute("select count(*) from storage.objects where bucket_id = 'receipts'").fetchone()[0] == 1) == bool(view)
    assert _try(db, who, lambda c: c.execute("insert into storage.objects (bucket_id, name) values ('receipts', %s)",
                                              (f"{bid}/new-{role}.pdf",)).rowcount == 1) == bool(add)
    assert _try(db, who, lambda c: c.execute("delete from storage.objects where name = %s",
                                              (f"{bid}/existing.pdf",)).rowcount == 1) == bool(delete)


@pytest.mark.parametrize("name", ["not-a-uuid/receipt.pdf", "receipt.pdf", "{bid}/", "{other}/receipt.pdf"])
def test_paths_outside_your_business_folder_are_refused(db, cafe, name):  # noqa: F811
    other = new_user(db, "Other", "Other Cafe")
    other_bid = db.execute("select business_id from public.business_members where user_id = %s", (other,)).fetchone()[0]
    path = name.format(bid=cafe["bid"], other=other_bid)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with acting_as(db, cafe["owner"]) as c:
            c.execute("insert into storage.objects (bucket_id, name) values ('receipts', %s)", (path,))


def test_other_buckets_are_unaffected(db, cafe):  # noqa: F811
    db.execute("insert into storage.buckets (id, name) values ('other', 'other') on conflict do nothing")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):  # no policy grants anything outside "receipts"
        with acting_as(db, cafe["owner"]) as c:
            c.execute("insert into storage.objects (bucket_id, name) values ('other', %s)", (f"{cafe['bid']}/x.pdf",))
