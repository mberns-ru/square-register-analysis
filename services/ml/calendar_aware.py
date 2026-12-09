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


def _features(idx: pd.DatetimeIndex, events: pd.DataFrame | None) -> pd.DataFrame:
    cal = calendar_features(idx, events)
    cal.insert(0, "weekday", idx.day_of_week)
    return cal


def yearly_growth(log_s: pd.Series, max_rate: float = 0.5) -> float:
    """Growth per year on a log scale: the median change from the same weekday 52 weeks earlier, over the last year
    (0 without a year of history). Same weekday a year apart is mostly the same point in the calendar, so this
    measures growth rather than seasonality."""
    yoy = (log_s - log_s.shift(364, freq="D")).dropna()
    yoy = yoy[yoy.index > log_s.index.max() - pd.Timedelta(days=365)]
    if len(yoy) < 90:
        return 0.0
    return float(np.clip(yoy.median(), -max_rate, max_rate))


class CalendarAware(Forecaster):
    name = "calendar_aware"
    description = ("Gradient-boosted trees on the academic calendar (term, finals, breaks, summer, move-in), public "
                   "holidays and the business's own events, plus weekday, with year-over-year growth on top; learned from the business's "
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
        y = pd.Series(np.log1p(hist.clip(lower=0).to_numpy()), index=hist.index)  # refund-only days
        # Trees can't extend a trend past the data (they'd reuse the latest stretch, e.g. a slow summer, for every
        # future day), so growth is measured separately and taken out first, then added back to the forecast.
        rate = yearly_growth(y)
        years = lambda idx: (idx - origin).days.to_numpy() / 365.0  # noqa: E731
        model = HistGradientBoostingRegressor(max_iter=400, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=5,
                                              categorical_features=[0], early_stopping=False,
                                              random_state=self.random_state)
        model.fit(_features(hist.index, self.events), y.to_numpy() - rate * years(hist.index))
        fut = future_index(origin, horizon)
        pred = np.expm1(model.predict(_features(fut, self.events)) + rate * years(fut))
        return pd.Series(pred, index=fut).clip(lower=0)
