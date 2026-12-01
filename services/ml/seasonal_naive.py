"""Baseline: each day equals the same weekday in the last week of history. Any useful model should beat it."""

from __future__ import annotations

import pandas as pd

from services.ml.base import Forecaster, future_index, history


class SeasonalNaive(Forecaster):
    name = "seasonal_naive"
    description = "Baseline: each day repeats the same weekday from the last week of data. Other models should beat it."

    def forecast(self, s: pd.Series, origin: pd.Timestamp, horizon: int) -> pd.Series:
        last_week = history(s, origin).iloc[-7:]
        by_weekday = dict(zip(last_week.index.day_of_week, last_week.values))
        fut = future_index(origin, horizon)
        return pd.Series([float(by_weekday.get(d.day_of_week, 0.0)) for d in fut], index=fut)
