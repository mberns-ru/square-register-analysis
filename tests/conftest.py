"""Shared fixtures: the made-up Square exports, loaded once per test session."""

from __future__ import annotations

from datetime import date
from pathlib import Path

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
    """What app.py gets: services.ingestion.load_dataset (the app only adds a Streamlit cache around it)."""
    from services.ingestion import load_dataset
    return load_dataset(sources(data_dir, "transactions"), sources(data_dir, "items"))


def build_ctx(ds: dict, start: date, end: date, window: int = 7):
    """Same Ctx construction as frontend/app.py (services.ingestion.make_ctx)."""
    from services.ingestion import make_ctx
    return make_ctx(ds, start, end, window)


@pytest.fixture(scope="session")
def ctx(dataset):
    return build_ctx(dataset, *LAST_90)


@pytest.fixture(scope="session")
def metrics(dataset):
    from services.metrics import Metrics
    return Metrics(dataset["tx"], dataset["items"])
