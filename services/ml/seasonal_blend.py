"""The default forecaster: weekday medians × seasonal month index, blended with last year × growth."""

from __future__ import annotations

import pandas as pd

from services.ml.base import Forecaster, mark_gaps


def month_index(s: pd.Series) -> pd.Series:
    """Average seasonal index per calendar month (1..12), from complete months only (1.0 = a typical month).
    Months that are missing data (mark_gaps) don't count, rather than counting as months without sales."""
    m = mark_gaps(s).resample("MS").mean()
    m = m[(m.index >= s.index.min()) & (m.index + pd.offsets.MonthEnd(0) <= s.index.max())]
    yr = m.groupby(m.index.year).transform("mean")
    idx = (m / yr).groupby(m.index.month).mean()
    return idx.reindex(range(1, 13)).fillna(1.0)


class SeasonalBlend(Forecaster):
    name = "seasonal_blend"
    description = ("Half from each weekday's median over the last 8 weeks scaled by the seasonal month index, half "
                   "from the same weekday last year scaled by recent year-over-year growth.")

    def __init__(self, weeks: int = 8):
        self.weeks = weeks

    def forecast(self, s: pd.Series, origin: pd.Timestamp, horizon: int) -> pd.Series:
        """Blend of (a) recent weekday medians scaled by the seasonal month index and (b) the same weekday last
        year (364 days back) scaled by recent year-over-year growth. Falls back to (a) without a year of history
        (or when last year's days are missing data)."""
        s = mark_gaps(s)
        a = self._weekday_season(s, origin, horizon)
        ly = s.reindex(a.index - pd.Timedelta(days=364))
        rec = s[(s.index > origin - pd.Timedelta(weeks=self.weeks)) & (s.index <= origin)]
        rec_ly = s.reindex(rec.index - pd.Timedelta(days=364))
        if ly.isna().any() or rec_ly.isna().any() or rec_ly.sum() <= 0:
            return a
        growth = rec.sum() / rec_ly.sum()
        return 0.5 * a + 0.5 * pd.Series(ly.values * growth, index=a.index)

    def _weekday_season(self, s: pd.Series, origin: pd.Timestamp, horizon: int) -> pd.Series:
        hist = s[s.index <= origin]
        recent = hist[hist.index > origin - pd.Timedelta(weeks=self.weeks)]
        level = recent.groupby(recent.index.day_of_week).median()
        midx = month_index(hist) if hist.count() > 400 else pd.Series(1.0, index=range(1, 13))
        rec_idx = midx.reindex(recent.index.month).mean()
        fut = pd.date_range(origin + pd.Timedelta(days=1), periods=horizon)
        vals = [level.get(d.day_of_week, 0) * midx[d.month] / rec_idx for d in fut]
        return pd.Series(vals, index=fut)
