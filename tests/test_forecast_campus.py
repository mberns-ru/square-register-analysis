"""Forecasting a campus café, whose busy and quiet periods follow the academic calendar."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from services.ml.base import rolling_evaluation
from services.ml.ensemble import Ensemble
from services.ml.seasonal_blend import SeasonalBlend
from tests.fixtures.campus_cafe import daily_sales, known_events
from utils.academic_calendar import academic_terms, describe, features, load_events, public_holidays


def test_ensemble_beats_the_current_default_on_a_campus_cafe():
    s = daily_sales()
    ev = known_events(through=s.index.max().date())
    table = rolling_evaluation({"seasonal_blend": SeasonalBlend(), "ensemble": Ensemble(events=ev)}, s, step=28)
    err = table.set_index("model")["weekly MAPE %"]
    assert err["ensemble"] < err["seasonal_blend"] - 2, table  # at least 2 points better on weekly totals


@pytest.mark.parametrize("year, fall_start, spring_start, spring_break", [
    (2025, date(2025, 9, 2), date(2025, 1, 21), date(2025, 3, 15)),
    (2026, date(2026, 9, 8), date(2026, 1, 20), date(2026, 3, 14)),
])
def test_academic_terms(year, fall_start, spring_start, spring_break):
    t = academic_terms(year)
    assert (t["fall"][0], t["spring"][0], t["spring_break"][0]) == (fall_start, spring_start, spring_break)
    assert t["fall"][0].weekday() == 1 and t["spring"][0].weekday() == 1  # Tuesdays


def test_features_and_events(tmp_path):
    f = tmp_path / "events.csv"
    f.write_text("date,end,kind,label\n2025-10-04,,event,Homecoming\n2025-12-24,2025-12-26,closed,Holiday closure\n")
    ev = load_events(f)
    x = features(pd.date_range("2025-10-03", "2025-12-26"), ev)
    assert x.loc["2025-10-04", "event"] == 1 and x.loc["2025-10-03", "event"] == 0
    assert x.loc["2025-12-25", ["closed", "holiday", "break"]].tolist() == [1, 1, 1]
    assert x.loc["2025-11-27", "break"] == 1 and x.loc["2025-11-27", "in_session"] == 0  # Thanksgiving recess
    assert "Thanksgiving Day" in public_holidays(date(2025, 1, 1), date(2025, 12, 31)).values()
    assert any("Homecoming" in line for line in describe(date(2025, 10, 1), date(2025, 10, 31), ev))
    assert load_events(None).empty and load_events(tmp_path / "missing.csv").empty


def test_calendar_aware_carries_growth_past_the_data():
    """Trees can't extend a trend, so growth is measured year over year and added back: a 90-day forecast from the
    start of a fall term must land near what sold (it used to be ~20% low, pulled down by the summer before)."""
    from services.ml.calendar_aware import CalendarAware, yearly_growth

    s = daily_sales()
    origin = pd.Timestamp("2025-08-31")
    hist = s[:origin]
    assert 0.03 < np.exp(yearly_growth(np.log1p(hist.clip(lower=0)))) - 1 < 0.15  # the fixture grows 8%/yr
    f = CalendarAware(events=known_events(through=origin.date())).forecast(hist, origin, 90)
    actual = s.reindex(f.index)
    assert abs(f.sum() / actual.sum() - 1) < 0.12
