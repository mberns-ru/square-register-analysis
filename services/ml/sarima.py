"""Seasonal ARIMA with a weekly cycle (statsmodels SARIMAX)."""

from __future__ import annotations

import warnings

import pandas as pd

from services.ml.base import Forecaster, future_index, history
from services.ml.seasonal_naive import SeasonalNaive


class Sarima(Forecaster):
    name = "sarima"
    description = ("Seasonal ARIMA(1,0,1)(1,1,1) with a 7-day cycle, fitted to the last 6 months (statsmodels). "
                   "Slower than the others.")
    MIN_DAYS = 56

    def __init__(self, fit_days: int = 182, order=(1, 0, 1), seasonal_order=(1, 1, 1, 7)):
        self.fit_days, self.order, self.seasonal_order = fit_days, order, seasonal_order

    def forecast(self, s: pd.Series, origin: pd.Timestamp, horizon: int) -> pd.Series:
        from statsmodels.tsa.statespace.sarimax import SARIMAX

        hist = history(s, origin).iloc[-self.fit_days:].astype(float)
        if len(hist) < self.MIN_DAYS:
            return SeasonalNaive().forecast(s, origin, horizon)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            fit = SARIMAX(hist.to_numpy(), order=self.order, seasonal_order=self.seasonal_order,
                          enforce_stationarity=False, enforce_invertibility=False).fit(disp=False, maxiter=200)
            values = fit.forecast(horizon)
        return pd.Series(values, index=future_index(origin, horizon)).clip(lower=0)
