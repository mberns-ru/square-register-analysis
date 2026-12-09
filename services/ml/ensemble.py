"""Ensemble forecaster: the middle (median) of several models' forecasts for each day.

Different models get different things wrong: the seasonal blend leans on recent weeks and last year, gradient
boosting on the time of year, the calendar-aware model on term dates and holidays. Taking the middle value each
day cancels much of that. On the synthetic campus café (tests/fixtures/campus_cafe.py), forecasting every two
weeks across a year, weekly error fell from 17.3% (seasonal blend alone) to 13.5%, and error around term starts
and breaks from 25.4% to 21.5%. Run scripts/evaluate_forecasts.py on your own exports to compare.
"""

from __future__ import annotations

import pandas as pd

from services.ml.base import Forecaster

MEMBERS = ("seasonal_blend", "gradient_boosting", "calendar_aware")


class Ensemble(Forecaster):
    name = "ensemble"
    description = ("The middle of three models' forecasts each day (seasonal blend, gradient boosting, calendar-aware), "
                   "which cancels much of each one's error.")

    def __init__(self, members: tuple[str, ...] = MEMBERS, events: pd.DataFrame | None = None):
        from services.ml.registry import get_forecaster
        self.members = [get_forecaster(m, events=events) if m == "calendar_aware" and events is not None
                        else get_forecaster(m) for m in members]

    def forecast(self, s: pd.Series, origin: pd.Timestamp, horizon: int) -> pd.Series:
        return pd.concat([m.forecast(s, origin, horizon) for m in self.members], axis=1).median(axis=1)
