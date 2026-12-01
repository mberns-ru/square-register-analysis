"""Save the fixture exports through the Data API, load them back, and require the same numbers and the same
pages as the CSVs produce: the CSV snapshot tests and golden page renders are rerun on the database copy."""

from __future__ import annotations

import pytest

from services import dataset
from services.metrics import Metrics
from tests import test_page_golden as golden
from tests import test_snapshots as snap
from tests.conftest import sources
from tests.db.conftest import api_client, new_user
from tests.registry import DATASETS


@pytest.fixture(scope="session")
def saved(postgrest_url, db_url, data_dir):
    """All 24 months saved by an owner through PostgREST (committed), plus the upload results."""
    import psycopg
    with psycopg.connect(**db_url, autocommit=True) as c:
        owner = new_user(c, "Robin Park", "Round Trip Cafe")
        bid = str(c.execute("select business_id from public.business_members where user_id = %s", (owner,)).fetchone()[0])
    client = api_client(postgrest_url, owner)
    results = dataset.save_uploads(client, bid, sources(data_dir, "transactions"), sources(data_dir, "items"))
    return {"client": client, "business_id": bid, "owner": owner, "results": results}


@pytest.fixture(scope="session")
def db_dataset(saved):
    ds = dataset.load_business_dataset(saved["client"], saved["business_id"])
    DATASETS["db"] = ds
    return ds


@pytest.fixture(scope="session")
def db_metrics(db_dataset):
    return Metrics(db_dataset["tx"], db_dataset["items"])


def test_every_file_saved(saved):
    res = saved["results"]
    assert [r.error for r in res if r.error] == []
    assert len(res) == 49  # 25 transaction files (one is a duplicate month) + 24 item files
    march = [r for r in res if "2025-03-01-2025-04-01" in r.file_name and r.kind == "transactions"]
    assert [r.replaced for r in march] == [False, True]  # the second copy of a month replaces the first
    from models.repositories import uploads
    hist = uploads.history(saved["client"], saved["business_id"])
    assert sum(h["kind"] == "transactions" for h in hist) == 24 and sum(h["kind"] == "items" for h in hist) == 24
    assert sum(r.rejected for r in res if r.kind == "transactions") == 2  # the bad date + the duplicate payment


def test_rows_match_the_csv_load(db_dataset, dataset):
    assert len(db_dataset["tx"]) == len(dataset["tx"]) and len(db_dataset["items"]) == len(dataset["items"])
    for col in ["Net Sales", "Gross Sales", "Tip", "Fees", "Card", "Cash"]:
        assert db_dataset["tx"][col].sum() == pytest.approx(dataset["tx"][col].sum())
    assert db_dataset["items"]["Qty"].sum() == pytest.approx(dataset["items"]["Qty"].sum())


def test_data_quality_report(db_dataset, dataset):
    db, csv = db_dataset["tx_report"], dataset["tx_report"]
    assert (db.bad_dates, db.duplicates, db.voided, db.rows_kept) == (csv.bad_dates, csv.duplicates, csv.voided,
                                                                       csv.rows_kept)
    assert {k: v for k, v in db.extra.items() if k != "Duplicate files skipped"} == \
        {k: v for k, v in csv.extra.items() if k != "Duplicate files skipped"}


# The CSV snapshot tests, on the database copy (same snapshot files) -----------------------------------
def test_daily_table(db_dataset):
    snap.test_daily_table(db_dataset)


def test_metrics(db_metrics):
    snap.test_metric_total(db_metrics)
    for by in ["day", "week", "month", "weekday", "daypart", "hour", "category", "item", "dining_option"]:
        snap.test_metric_by(db_metrics, by)
    snap.test_compare_periods(db_metrics)
    snap.test_top_items_and_movers(db_metrics)
    snap.test_anomalies_refunds_best_worst(db_metrics)


def test_forecast_and_reports(db_dataset):
    snap.test_forecast_and_backtest(db_dataset)
    snap.test_profit_and_loss(db_dataset)
    snap.test_monthly_report_html(db_dataset)


@pytest.mark.parametrize("q", snap.QUESTIONS)
def test_analyst(db_metrics, q):
    snap.test_analyst_rule_based(db_metrics, q)


@pytest.mark.parametrize("page", golden.DATA_PAGES)
def test_pages_render_the_same(db_dataset, data_dir, page):
    """Every page drawn from the database copy matches the CSV version: same text, tables and chart data (within
    float rounding). The Reports page's data-quality tables differ by design (upload history vs files read)."""
    db, csv = golden.render_values(page, "registry:db"), golden.render_values(page, data_dir)
    if page == "reports":
        db["dataframes"], csv["dataframes"] = db["dataframes"][:1], csv["dataframes"][:1]  # keep the P&L table
    golden.assert_same_render(db, csv)


def test_render_comparison_catches_a_five_dollar_change(db_dataset, data_dir):
    from services.ingestion import daily_table
    tx = db_dataset["tx"].copy()
    i = tx.index[tx["Day"] == tx["Day"].max()][0]
    tx.loc[i, "Net Sales"] += 5.0
    DATASETS["db_changed"] = {**db_dataset, "tx": tx, "daily": daily_table(tx)}
    with pytest.raises(AssertionError):
        golden.assert_same_render(golden.render_values("overview", "registry:db_changed"),
                                  golden.render_values("overview", data_dir))
