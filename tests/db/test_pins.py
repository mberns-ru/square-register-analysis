"""Pinned AI Analyst answers saved with the business: who may read, pin and unpin (row-level security), the API, and
the JSON round trip of answer tables."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from models.repositories.pins import table_from_json, table_to_json
from tests.db.conftest import acting_as, psycopg
from tests.db.test_api_db import api, bearer, people  # noqa: F401  (fixtures)
from tests.db.test_roles import _try, cafe  # noqa: F401  (fixture: owner, manager, viewer, admin, outsider)

INSERT = ("insert into core.pinned_insights (business_id, page, question, bars, tables) "
          "values (%s, 'Overview', 'Top items?', '[[\"Morning\", 4.5]]', '[]') returning pin_id")


@pytest.mark.parametrize("role, read, add", [
    ("owner", 1, 1), ("manager", 1, 1), ("viewer", 1, 1), ("admin", 1, 0), ("outsider", 0, 0),
])
def test_who_reads_and_pins(db, cafe, role, read, add):  # noqa: F811
    db.execute(INSERT, (cafe["bid"],))
    assert _try(db, cafe[role], lambda c: c.execute("select count(*) from core.pinned_insights where business_id = %s",
                                                    (cafe["bid"],)).fetchone()[0] == 1) == bool(read)
    assert _try(db, cafe[role], lambda c: c.execute(INSERT, (cafe["bid"],)).fetchone()) == bool(add)


def test_without_the_analyst_switch_you_cant_pin(db, cafe):  # noqa: F811
    db.execute("update public.business_members set permissions = '{view_pnl}' where user_id = %s", (cafe["viewer"],))
    assert not _try(db, cafe["viewer"], lambda c: c.execute(INSERT, (cafe["bid"],)).fetchone())


def test_only_the_pinner_or_team_managers_unpin(db, cafe):  # noqa: F811
    with acting_as(db, cafe["viewer"]) as c:
        pid = c.execute(INSERT, (cafe["bid"],)).fetchone()[0]
    delete = "delete from core.pinned_insights where pin_id = %s"
    assert not _try(db, cafe["manager"], lambda c: c.execute(delete, (pid,)).rowcount)  # no manage_team switch
    assert _try(db, cafe["owner"], lambda c: c.execute(delete, (pid,)).rowcount)       # owners manage the team
    with acting_as(db, cafe["viewer"]) as c:
        pid = c.execute(INSERT, (cafe["bid"],)).fetchone()[0]
        assert c.execute(delete, (pid,)).rowcount == 1                                   # your own pin


def test_you_pin_as_yourself_on_a_known_page(db, cafe):  # noqa: F811
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with acting_as(db, cafe["viewer"]) as c:
            c.execute("insert into core.pinned_insights (business_id, page, question, created_by) "
                      "values (%s, 'Overview', 'q', %s)", (cafe["bid"], cafe["owner"]))
    with pytest.raises(psycopg.errors.CheckViolation):
        with acting_as(db, cafe["owner"]) as c:
            c.execute("insert into core.pinned_insights (business_id, page, question) values (%s, 'Nowhere', 'q')",
                      (cafe["bid"],))


def test_pins_go_with_the_business(db, cafe):  # noqa: F811
    db.execute(INSERT, (cafe["bid"],))
    db.execute("delete from public.businesses where business_id = %s", (cafe["bid"],))
    assert db.execute("select count(*) from core.pinned_insights").fetchone() == (0,)


def test_table_json_round_trip():
    df = pd.DataFrame({"daypart": pd.Categorical(["Morning", "Midday"]), "Net Sales": [1234.5, None],
                       "Day": pd.to_datetime(["2026-07-01", "2026-07-02"]), 5: [1, 2]})
    j = table_to_json("By daypart", df)
    json.dumps(j)  # plain JSON
    title, back = table_from_json(j)
    assert title == "By daypart" and list(back.columns) == ["daypart", "Net Sales", "Day", "5"]
    assert back["daypart"].tolist() == ["Morning", "Midday"] and back["Net Sales"].iloc[0] == 1234.5
    assert pd.isna(back["Net Sales"].iloc[1]) and back["Day"].iloc[0].startswith("2026-07-01")
    assert len(table_to_json("big", pd.DataFrame({"x": range(1000)}))["rows"]) == 200


def test_pins_over_the_api(api, people):  # noqa: F811
    base = f"/api/businesses/{people['bid']}/pins"
    body = {"page": "Items", "question": "Top 5 items in July", "answer_text": "Latte led.",
            "bars": [["Morning", 3.5]], "tables": [{"title": "Top items", "columns": ["Item", "Units"],
                                                    "rows": [["Latte", 120], ["Mocha", 80]]}]}
    r = api.client.post(base, headers=bearer(people["viewer"]), json=body)
    assert r.status_code == 201, r.text
    mine = [p for p in r.json() if p["question"] == "Top 5 items in July"]
    assert mine and mine[-1]["tables"][0]["rows"][0] == ["Latte", 120] and mine[-1]["bars"] == [["Morning", 3.5]]
    pid = mine[-1]["pin_id"]
    # the whole team sees it; another member without manage_team can't remove it; its pinner can
    assert any(p["pin_id"] == pid for p in api.client.get(base, headers=bearer(people["manager"])).json())
    r = api.client.delete(f"{base}/{pid}", headers=bearer(people["manager"]))
    assert r.status_code == 403 and "Only the person who pinned it" in r.json()["detail"]
    assert api.client.delete(f"{base}/{pid}", headers=bearer(people["viewer"])).status_code == 204
    assert api.client.post(base, headers=bearer(people["outsider"]), json=body).status_code == 404
    assert api.client.post(base, headers=bearer(people["viewer"]), json={**body, "page": "Nowhere"}).status_code == 422
