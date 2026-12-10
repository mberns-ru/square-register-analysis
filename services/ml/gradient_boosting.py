"""Gradient-boosted trees on calendar features (scikit-learn HistGradientBoostingRegressor)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from services.ml.base import Forecaster, future_index, history
from services.ml.seasonal_naive import SeasonalNaive


def _features(idx: pd.DatetimeIndex, start: pd.Timestamp, s: pd.Series) -> pd.DataFrame:
    """Only things known in advance for any future day: the calendar, the trend, and the same weekday a year
    earlier (364 days back, so it is known for horizons up to a year)."""
    doy = idx.day_of_year.to_numpy()
    last_year = s.reindex(idx - pd.Timedelta(days=364)).to_numpy()
    return pd.DataFrame({
        "weekday": idx.day_of_week, "month": idx.month,
        "doy_sin": np.sin(2 * np.pi * doy / 365.25), "doy_cos": np.cos(2 * np.pi * doy / 365.25),
        "t": (idx - start).days, "last_year": last_year,
    }, index=idx)


class GradientBoosting(Forecaster):
    name = "gradient_boosting"
    description = ("Learns from your history which things go with busy and slow days (weekday, month, time of "
                   "year, last year's sales) and combines them, including patterns that only show up together.")
    MIN_DAYS = 56

    def __init__(self, random_state: int = 0):
        self.random_state = random_state

    def forecast(self, s: pd.Series, origin: pd.Timestamp, horizon: int) -> pd.Series:
        from sklearn.ensemble import HistGradientBoostingRegressor

        hist = history(s, origin).astype(float)
        if len(hist) < self.MIN_DAYS:
            return SeasonalNaive().forecast(s, origin, horizon)
        start = hist.index.min()
        X = _features(hist.index, start, hist)
        if X["last_year"].notna().sum() < 28:  # under ~13 months of history: last year isn't known yet
            X = X.drop(columns="last_year")
        model = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.05, max_leaf_nodes=15,
                                              categorical_features=[0], early_stopping=False,
                                              random_state=self.random_state)
        model.fit(X, hist.to_numpy())
        fut = future_index(origin, horizon)
        return pd.Series(model.predict(_features(fut, start, hist)[X.columns]), index=fut).clip(lower=0)
