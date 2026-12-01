"""Shared fixtures: the made-up Square exports, loaded once per test session."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from tests.fixtures.square_fixtures import write_fixtures

# Fixed periods used across tests (the fixture data runs 2024-09-01 .. 2026-08-31)
DATA_MAX = date(2026, 8, 31)
LAST_90 = (date(2026, 6, 3), DATA_MAX)
MARCH_2026 = (date(2026, 3, 1), date(2026, 3, 31))
JULY_2026 = (date(2026, 7, 1), date(2026, 7, 31))
JULY_2025 = (date(2025, 7, 1), date(2025, 7, 31))


@pytest.fixture(scope="session")
def data_dir(tmp_path_factory) -> Path:
    return write_fixtures(tmp_path_factory.mktemp("square") / "data")


def sources(data_dir, kind: str) -> list[tuple]:
    return [(p.name, p) for p in sorted((data_dir / kind).glob("*.csv"))]


@pytest.fixture(scope="session")
def dataset(data_dir) -> dict:
    """What app.py gets from load_dataset(), built from the undecorated loaders (no Streamlit cache)."""
    from services.ingestion import _load, daily_table
    tx, tx_rep = _load(sources(data_dir, "transactions"), "transactions")
    items, it_rep = _load(sources(data_dir, "items"), "items")
    return {"tx": tx, "items": items, "tx_report": tx_rep, "items_report": it_rep, "daily": daily_table(tx)}


def build_ctx(ds: dict, start: date, end: date, window: int = 7):
    """Same Ctx construction as frontend/app.py."""
    from services.ingestion import Ctx
    from utils.dates import filter_range
    daily_all = ds["daily"]
    return Ctx(
        tx_all=ds["tx"], items_all=ds["items"],
        tx=filter_range(ds["tx"], start, end), items=filter_range(ds["items"], start, end),
        daily_all=daily_all,
        daily=filter_range(daily_all, start, end).reindex(pd.date_range(start, end), fill_value=0),
        start=start, end=end, window=window, tx_report=ds["tx_report"], items_report=ds["items_report"],
    )


@pytest.fixture(scope="session")
def ctx(dataset):
    return build_ctx(dataset, *LAST_90)


@pytest.fixture(scope="session")
def metrics(dataset):
    from services.metrics import Metrics
    return Metrics(dataset["tx"], dataset["items"])
