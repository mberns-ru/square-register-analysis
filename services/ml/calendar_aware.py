"""Calendar-aware forecaster: gradient-boosted trees on what the calendar says about each day.

For a campus café most of the year-to-year shape comes from the academic calendar (term, finals, breaks,
summer, move-in), public holidays and local events, not from the month. This model learns how much each of those
moves sales from the business's own history, then applies them to the days ahead. It works on the log of sales,
so effects multiply ("summer is about 45% of term") and growth carries over.

Calendar: utils/academic_calendar.py (approximate Rutgers dates + US holidays) plus the business's events file
(EVENTS_FILE setting), which can list football games, closures and exact term dates.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from services.ml.base import Forecaster, future_index, history
from services.ml.seasonal_naive import SeasonalNaive
from utils.academic_calendar import features as calendar_features
from utils.academic_calendar import load_events


def _features(idx: pd.DatetimeIndex, start: pd.Timestamp, events: pd.DataFrame | None) -> pd.DataFrame:
    cal = calendar_features(idx, events)
    cal.insert(0, "weekday", idx.day_of_week)
    cal["t"] = (idx - start).days / 365.0
    return cal


class CalendarAware(Forecaster):
    name = "calendar_aware"
    description = ("Gradient-boosted trees on the academic calendar (term, finals, breaks, summer, move-in), public "
                   "holidays and the business's own events, plus weekday and growth; learned from the business's "
                   "history on a log scale.")
    MIN_DAYS = 120

    def __init__(self, events: pd.DataFrame | None = None, random_state: int = 0):
        if events is None:
            import config
            events = load_events(config.get_settings().events_file)
        self.events, self.random_state = events, random_state

    def forecast(self, s: pd.Series, origin: pd.Timestamp, horizon: int) -> pd.Series:
        from sklearn.ensemble import HistGradientBoostingRegressor

        hist = history(s, origin).astype(float).dropna()
        if len(hist) < self.MIN_DAYS:
            return SeasonalNaive().forecast(s, origin, horizon)
        start = hist.index.min()
        model = HistGradientBoostingRegressor(max_iter=400, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=5,
                                              categorical_features=[0], early_stopping=False,
                                              random_state=self.random_state)
        model.fit(_features(hist.index, start, self.events), np.log1p(hist.clip(lower=0).to_numpy()))  # refund-only days
        fut = future_index(origin, horizon)
        pred = np.expm1(model.predict(_features(fut, start, self.events)))
        return pd.Series(pred, index=fut).clip(lower=0)
