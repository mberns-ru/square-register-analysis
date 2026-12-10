"""Every forecaster honours the same contract; the robust detector fixes the old one's over-flagging."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from services import forecast
from services.ml.base import backtest, mark_gaps
from services.ml.registry import DETECTORS, FORECASTERS, get_detector, get_forecaster
from tests.snapshot import assert_snapshot

NAMES = list(FORECASTERS)
ORIGIN = pd.Timestamp("2026-05-31")


@pytest.fixture(scope="module")
def sales(dataset):
    return dataset["daily"]["Net Sales"]


@pytest.mark.parametrize("name", NAMES)
def test_forecast_contract(sales, name):
    m = get_forecaster(name)
    f = m.forecast(sales, ORIGIN, 30)
    assert list(f.index) == list(pd.date_range("2026-06-01", periods=30))
    assert not f.isna().any() and (f >= 0).all()
    pd.testing.assert_series_equal(f, get_forecaster(name).forecast(sales, ORIGIN, 30))  # deterministic


@pytest.mark.parametrize("name", NAMES)
def test_no_look_ahead(sales, name):
    scrambled = sales.copy()
    scrambled[scrambled.index > ORIGIN] = 99999.0
    m = get_forecaster(name)
    pd.testing.assert_series_equal(m.forecast(sales, ORIGIN, 14), m.forecast(scrambled, ORIGIN, 14))


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("days", [10, 60])
def test_short_history_still_forecasts(name, days):
    idx = pd.date_range("2026-01-01", periods=days)
    s = pd.Series(np.where(idx.day_of_week == 5, 200.0, 100.0), index=idx)
    f = get_forecaster(name).forecast(s, idx[-1], 14)
    assert len(f) == 14 and not f.isna().any() and (f >= 0).all()


@pytest.mark.parametrize("name", NAMES)
def test_steady_weekly_pattern_is_learned(name):
    idx = pd.date_range("2025-01-01", periods=500)
    s = pd.Series(np.where(idx.day_of_week >= 5, 400.0, 250.0), index=idx)
    f = get_forecaster(name).forecast(s, idx[-1], 14)
    expected = np.where(f.index.day_of_week >= 5, 400.0, 250.0)
    assert np.allclose(f.to_numpy(), expected, rtol=0.05), (name, f.round(1).tolist())


def test_comparison_ranks_every_model_after_a_year_of_history(dataset):
    table = forecast.compare_models(dataset["daily"])
    assert sorted(table["Model"]) == sorted(NAMES) and table["Backtest error %"].is_monotonic_increasing
    assert set(FORECASTERS) == {"seasonal_blend", "gradient_boosting", "ensemble"}
    first = dataset["daily"].index.min()
    bt = forecast.walk_forward("seasonal_blend", dataset["daily"]["Net Sales"], 28)
    assert (bt.errors["origin"] - first).dt.days.min() >= forecast.INITIAL_TRAIN_DAYS  # a year to learn from first
    assert bt.errors["origin"].nunique() == forecast.TEST_WINDOWS
    assert forecast.compare_models_cached(dataset).equals(table)
    assert forecast.compare_models_cached(dataset) is forecast.compare_models_cached(dataset)  # computed once


def test_forecasts_and_backtests_are_pinned(sales):
    def pinned(names):
        out = {}
        for name in names:
            m = get_forecaster(name)
            bt = backtest(m, sales, 28)
            out[name] = {"forecast_28": m.forecast(sales, sales.index.max(), 28).round(4), "mape": bt.mape,
                         "rel_sd": bt.rel_sd}
        return out
    # Plain arithmetic: identical on every machine
    assert_snapshot("ml_forecasters_exact", pinned(["seasonal_blend"]))
    # Fitted (scikit-learn): last digits differ between machines and math libraries, so these are pinned to within
    # 1%, which still catches any real change to a model
    assert_snapshot("ml_forecasters_fitted", pinned(["gradient_boosting", "ensemble"]), rel_tol=1e-2)


# Anomalies ----------------------------------------------------------------------------------------
def _noisy(seed):
    idx = pd.date_range("2025-01-01", periods=240)
    rng = np.random.default_rng(seed)
    s = pd.Series(300 * np.where(idx.day_of_week >= 5, 1.3, 1.0) + rng.normal(0, 25, len(idx)), index=idx)
    s[pd.Timestamp("2025-07-15")] = 900
    return s


def test_robust_detector_is_the_default_and_finds_the_spike_with_few_false_alarms():
    assert get_detector().name == "robust_zscore" and set(DETECTORS) == {"robust_zscore", "weekday_zscore"}
    robust, old = get_detector(), get_detector("weekday_zscore")
    false_new, false_old = [], []
    for seed in range(10):
        s = _noisy(seed)
        new = robust.detect(s, "2025-04-01", "2025-08-28", window=28)  # its default threshold
        assert pd.Timestamp("2025-07-15") in set(new["Day"])
        false_new.append(len(new) - 1)
        false_old.append(len(old.detect(s, "2025-04-01", "2025-08-28", window=28, threshold=2.0)) - 1)
    assert np.mean(false_new) <= 2 and np.mean(false_old) >= 10 * np.mean(false_new) / 2


def test_robust_detector_handles_flat_and_closed_days():
    idx = pd.date_range("2025-01-01", periods=200)
    flat = pd.Series(300.0, index=idx)
    assert get_detector().detect(flat, "2025-03-01", "2025-07-01").empty  # no division by zero, nothing flagged
    flat[pd.Timestamp("2025-06-10")] = 0.0  # a closed day stands out
    out = get_detector().detect(flat, "2025-03-01", "2025-07-01")
    assert list(out["Day"]) == [pd.Timestamp("2025-06-10")] and out.iloc[0]["Change %"] == -100


def test_months_never_uploaded_are_missing_not_zero_sales(sales):
    """A long run of zero days (months never uploaded) mustn't drag a forecast down: every model forecasts exactly
    as if those days weren't in the series at all, and still learns from the history before them."""
    from services.ml.base import history
    origin = sales.index.max()
    gap = (sales.index > origin - pd.Timedelta(days=400)) & (sales.index <= origin - pd.Timedelta(days=60))
    gapped = sales.copy()
    gapped[gap] = 0
    assert mark_gaps(gapped).isna().sum() == 340 and mark_gaps(sales).notna().all()
    # all the data around the gap is learned from: nothing before it is thrown away
    assert history(gapped, origin).index.equals(sales.index[~gap])
    recent = sales[sales.index > origin - pd.Timedelta(days=60)]
    for name in NAMES:
        f = get_forecaster(name).forecast(gapped, origin, 28)
        without = get_forecaster(name).forecast(sales[~gap], origin, 28)
        pd.testing.assert_series_equal(f, without, rtol=1e-6, obj=name)
        assert f.mean() > 0.5 * recent.mean(), name
