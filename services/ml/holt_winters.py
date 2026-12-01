"""Holt-Winters exponential smoothing with a weekly season (statsmodels)."""

from __future__ import annotations

import warnings

import pandas as pd

from services.ml.base import Forecaster, future_index, history
from services.ml.seasonal_naive import SeasonalNaive


class HoltWinters(Forecaster):
    name = "holt_winters"
    description = ("Exponential smoothing: a level, a damped trend and an additive day-of-week pattern, fitted to "
                   "the last year of data (statsmodels).")
    MIN_DAYS = 28

    def __init__(self, fit_days: int = 365):
        self.fit_days = fit_days

    def forecast(self, s: pd.Series, origin: pd.Timestamp, horizon: int) -> pd.Series:
        from statsmodels.tsa.holtwinters import ExponentialSmoothing

        hist = history(s, origin).iloc[-self.fit_days:].astype(float)
        if len(hist) < self.MIN_DAYS:  # not enough weeks to estimate a weekly pattern
            return SeasonalNaive().forecast(s, origin, horizon)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # convergence chatter on noisy short series
            fit = ExponentialSmoothing(hist.to_numpy(), trend="add", damped_trend=True, seasonal="add",
                                       seasonal_periods=7, initialization_method="estimated").fit()
            values = fit.forecast(horizon)
        return pd.Series(values, index=future_index(origin, horizon)).clip(lower=0)
