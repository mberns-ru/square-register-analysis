"""Ensemble: the average of two regularised linear regressions, Ridge and Lasso (scikit-learn).

Both learn, on a log scale, how much each known-in-advance thing moves a day's sales: the weekday, the time of year,
the academic calendar (term, finals, breaks, move-in, summer), public holidays and the business's own events, and
the same weekday last year. Ridge shrinks every effect a little; Lasso drops the ones that don't matter; averaging
the two keeps either from over-reacting. Growth is measured year over year and added back, since a linear trend
fitted inside the regression would chase the last season.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from services.ml.base import Forecaster, future_index, history, yearly_growth
from services.ml.seasonal_naive import SeasonalNaive
from utils.academic_calendar import features as calendar_features
from utils.academic_calendar import load_events


def _design(idx: pd.DatetimeIndex, events: pd.DataFrame | None, last_year: pd.Series | None) -> pd.DataFrame:
    X = calendar_features(idx, events).astype(float)
    for d in range(1, 7):  # weekday (Monday is the reference)
        X[f"wd{d}"] = (idx.day_of_week == d).astype(float)
    doy = idx.day_of_year.to_numpy()
    for k in (1, 2):  # the time of year, smoothly
        X[f"sin{k}"] = np.sin(2 * np.pi * k * doy / 365.25)
        X[f"cos{k}"] = np.cos(2 * np.pi * k * doy / 365.25)
    if last_year is not None:
        X["last_year"] = last_year.to_numpy()
    return X


class Ensemble(Forecaster):
    name = "ensemble"
    description = ("Averages two careful statistical models that weigh the weekday, the time of year, the "
                   "academic calendar, holidays and last year's sales, so no single pattern takes over.")
    MIN_DAYS = 56

    def __init__(self, events: pd.DataFrame | None = None, ridge_alpha: float = 10.0, lasso_alpha: float = 0.02):
        if events is None:
            import config
            events = load_events(config.get_settings().events_file)
        self.events, self.ridge_alpha, self.lasso_alpha = events, ridge_alpha, lasso_alpha

    def forecast(self, s: pd.Series, origin: pd.Timestamp, horizon: int) -> pd.Series:
        from sklearn.linear_model import Lasso, Ridge
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler

        hist = history(s, origin).astype(float).dropna()
        if len(hist) < self.MIN_DAYS:
            return SeasonalNaive().forecast(s, origin, horizon)
        y = pd.Series(np.log1p(hist.clip(lower=0).to_numpy()), index=hist.index)  # refund-only days count as 0
        rate = yearly_growth(y)

        def years(idx):
            return (idx - origin).days.to_numpy() / 365.0
        level = pd.Series(y.to_numpy() - rate * years(y.index), index=y.index)  # sales with growth taken out
        fut = future_index(origin, horizon)

        weekday_mean = level.groupby(level.index.day_of_week).mean()

        def same_day_last_year(idx):
            """The same weekday 52 weeks earlier (growth taken out); its weekday's average where that's unknown."""
            v = pd.Series(level.reindex(idx - pd.Timedelta(days=364)).to_numpy(), index=idx)
            fallback = pd.Series(weekday_mean.reindex(idx.day_of_week).to_numpy(), index=idx)
            return v.fillna(fallback).fillna(level.mean())

        use_ly = level.reindex(level.index - pd.Timedelta(days=364)).notna().sum() >= 90  # over ~15 months of data
        X = _design(level.index, self.events, same_day_last_year(level.index) if use_ly else None)
        Xf = _design(fut, self.events, same_day_last_year(fut) if use_ly else None)
        keep = X.columns[X.std() > 0]  # calendar flags that never occur in the history carry no information
        X, Xf = X[keep], Xf[keep]
        preds = []
        for reg in (Ridge(alpha=self.ridge_alpha), Lasso(alpha=self.lasso_alpha, max_iter=20000, tol=1e-4)):
            model = make_pipeline(StandardScaler(), reg).fit(X, level.to_numpy())
            preds.append(model.predict(Xf))
        pred = np.mean(preds, axis=0) + rate * years(fut)
        return pd.Series(np.expm1(pred), index=fut).clip(lower=0)
