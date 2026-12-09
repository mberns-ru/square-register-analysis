"""Interfaces every ML algorithm implements, and the backtest that scores any forecaster the same way.

To add an algorithm: subclass Forecaster or AnomalyDetector in its own module, then register it in registry.py.
Inputs are daily series indexed by calendar day (gaps filled with 0), so algorithms stay independent of Square's
export format. Long runs of zeros are missing data, not sales: see mark_gaps() and history().
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

import numpy as np
import pandas as pd


class Forecaster(ABC):
    name: str = ""
    description: str = ""

    @abstractmethod
    def forecast(self, s: pd.Series, origin: pd.Timestamp, horizon: int) -> pd.Series:
        """Predict the `horizon` days after `origin`, using only values of `s` up to and including `origin`."""


class AnomalyDetector(ABC):
    name: str = ""
    description: str = ""

    @abstractmethod
    def detect(self, daily: pd.Series, start, end, window: int, threshold: float) -> pd.DataFrame:
        """Unusual days in [start, end]. Columns: Day, Net Sales, Baseline, z, Change %, Weekday."""


GAP_DAYS = 28  # this many days in a row without sales is missing data (months never uploaded), not a closed shop


def mark_gaps(s: pd.Series, min_days: int = GAP_DAYS) -> pd.Series:
    """The series with every run of at least `min_days` zero days set to missing (NaN). Daily tables fill days
    without rows with 0, so a month that was never uploaded would otherwise look like a month without sales."""
    zero = s.fillna(0).eq(0)
    run_len = zero.groupby((zero != zero.shift()).cumsum()).transform("size")
    return s.mask(zero & (run_len >= min_days))


def history(s: pd.Series, origin: pd.Timestamp) -> pd.Series:
    """The part of a daily series a forecaster may use: everything up to and including origin, after the last
    stretch of missing data (mark_gaps), rounded to cents.
    Rounding removes floating-point noise (~1e-12) from summing in a different order, which iterative fits such as
    Holt-Winters would otherwise amplify: the same data then gives the same forecast from CSVs or the database."""
    h = s[s.index <= origin]
    missing = mark_gaps(h).isna() & h.notna()
    if missing.any():
        h = h[h.index > missing[missing].index.max()]
    return h.round(2)


def future_index(origin: pd.Timestamp, horizon: int) -> pd.DatetimeIndex:
    return pd.date_range(origin + pd.Timedelta(days=1), periods=horizon)


@dataclass
class Backtest:
    mape: float        # mean absolute % error on days with sales (nan when there isn't enough history)
    rel_sd: float      # spread of (actual - forecast) / forecast, used for the likely-range band
    errors: pd.DataFrame  # f (forecast), a (actual), origin; one row per scored day


def backtest(model: Forecaster, s: pd.Series, horizon: int, windows: int = 4,
             min_history_days: int = 90) -> Backtest:
    """Forecast the last `windows` stretches of `horizon` days from just before each, and compare with actuals."""
    errs = []
    for k in range(windows):
        origin = s.index.max() - pd.Timedelta(days=horizon * (k + 1))
        if origin - s.index.min() < pd.Timedelta(days=min_history_days):
            break
        f = model.forecast(s, origin, horizon)
        a = s.reindex(f.index)
        errs.append(pd.DataFrame({"f": f, "a": a, "origin": origin}))
    if not errs:
        return Backtest(np.nan, np.nan, pd.DataFrame())
    e = pd.concat(errs)
    e = e[e["a"] > 0]
    mape = (abs(e["f"] - e["a"]) / e["a"]).mean() * 100
    rel_sd = ((e["a"] - e["f"]) / e["f"].replace(0, np.nan)).std()
    return Backtest(mape, rel_sd, e)
