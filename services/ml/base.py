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
    """The part of a daily series a forecaster may use: every day up to and including origin, except stretches of
    missing data (mark_gaps), rounded to cents. Days before a missing stretch are kept: models learn from all the
    data there is, and a month that was never uploaded is simply left out rather than read as a month of $0.
    Rounding removes floating-point noise (~1e-12) from summing in a different order, which iterative fits such as
    Holt-Winters would otherwise amplify: the same data then gives the same forecast from CSVs or the database."""
    h = s[s.index <= origin]
    missing = mark_gaps(h).isna() & h.notna()
    return h[~missing].round(2)


def future_index(origin: pd.Timestamp, horizon: int) -> pd.DatetimeIndex:
    return pd.date_range(origin + pd.Timedelta(days=1), periods=horizon)


@dataclass
class Backtest:
    mape: float        # mean absolute % error on days with sales (nan when there isn't enough history)
    rel_sd: float      # spread of (actual - forecast) / forecast, used for the likely-range band
    errors: pd.DataFrame  # f (forecast), a (actual), origin; one row per scored day


def yearly_growth(log_s: pd.Series, max_rate: float = 0.5) -> float:
    """Growth per year on a log scale: the median change from the same weekday 52 weeks earlier, over the last year
    (0 without a year of history). Same weekday a year apart is mostly the same point in the calendar, so this
    measures growth rather than seasonality."""
    yoy = (log_s - log_s.shift(364, freq="D")).dropna()
    yoy = yoy[yoy.index > log_s.index.max() - pd.Timedelta(days=365)]
    if len(yoy) < 90:
        return 0.0
    return float(np.clip(yoy.median(), -max_rate, max_rate))


def backtest(model: Forecaster, s: pd.Series, horizon: int, windows: int = 4,
             min_history_days: int = 90, train_days: int | None = None) -> Backtest:
    """Forecast the last `windows` stretches of `horizon` days from just before each, and compare with actuals.
    With `train_days`, each forecast learns only from that many days before its start."""
    errs = []
    for k in range(windows):
        origin = s.index.max() - pd.Timedelta(days=horizon * (k + 1))
        if origin - s.index.min() < pd.Timedelta(days=min_history_days):
            break
        f = model.forecast(s[s.index > origin - pd.Timedelta(days=train_days)] if train_days else s, origin, horizon)
        a = s.reindex(f.index)
        errs.append(pd.DataFrame({"f": f, "a": a, "origin": origin}))
    if not errs:
        return Backtest(np.nan, np.nan, pd.DataFrame())
    e = pd.concat(errs)
    e = e[e["a"] > 0]
    mape = (abs(e["f"] - e["a"]) / e["a"]).mean() * 100
    rel_sd = ((e["a"] - e["f"]) / e["f"].replace(0, np.nan)).std()
    return Backtest(mape, rel_sd, e)


def rolling_evaluation(models: dict[str, "Forecaster"], s: pd.Series, horizon: int = 28, step: int = 14,
                       span_days: int = 364, transition_days: pd.DatetimeIndex | None = None) -> pd.DataFrame:
    """Score forecasters across a whole year instead of only the latest weeks: forecast `horizon` days from an
    origin every `step` days over the last `span_days`, and compare with what actually sold.

    Returns one row per model: daily MAPE (days with sales), weekly MAPE (error of 7-day totals, what staffing and
    ordering use), bias (+ = forecasts too high), and daily MAPE on windows containing any `transition_days`
    (e.g. the first days of a term or a break), where calendar effects matter most."""
    end = s.index.max() - pd.Timedelta(days=horizon)
    origins = pd.date_range(end - pd.Timedelta(days=span_days), end, freq=f"{step}D")
    rows = []
    for name, model in models.items():
        errs = []
        for o in origins:
            f = model.forecast(s, o, horizon)
            a = s.reindex(f.index)
            trans = bool(transition_days is not None and transition_days.isin(f.index).any())
            errs.append(pd.DataFrame({"f": f, "a": a, "origin": o, "transition": trans}))
        e = pd.concat(errs)
        day = e[e["a"] > 0]
        ape = (day["f"] - day["a"]).abs() / day["a"]
        wk = e.assign(week=(e.index - e["origin"]).dt.days // 7).groupby(["origin", "week"])[["f", "a"]].sum()
        wk = wk[wk["a"] > 0]
        rows.append({"model": name,
                     "daily MAPE %": ape.mean() * 100,
                     "weekly MAPE %": ((wk["f"] - wk["a"]).abs() / wk["a"]).mean() * 100,
                     "bias %": ((day["f"] - day["a"]) / day["a"]).mean() * 100,
                     "transition daily MAPE %": ape[day["transition"]].mean() * 100,
                     "windows": len(origins)})
    return pd.DataFrame(rows).sort_values("weekly MAPE %").reset_index(drop=True)
