"""Forecast page data: sales forecast with a likely range, staffing grid and prep list."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from services.ml.base import Backtest, backtest, mark_gaps
from services.ml.registry import DEFAULT_FORECASTER, FORECASTERS, get_forecaster
from services.ml.seasonal_blend import month_index
from utils.constants import DAYPARTS, WEEKDAYS

BAND_Z = 1.28          # ~80% likely range
FALLBACK_REL_SD = 0.15  # band width when there isn't enough history to backtest
MAX_BACKTEST_HORIZON = 28


AUTO = "auto"
SMOOTH_DAYS = 7  # the smoothed view: a centred 7-day average, so each point covers one of every weekday
TRAIN_CHOICES = (None, 730, 365, 182)  # all history, 2 years, 1 year, 6 months (longest first: ties keep more)


@dataclass
class SalesForecast:
    model: str
    origin: pd.Timestamp     # last day the model learns from; the forecast starts the day after
    sales: pd.Series         # forecast net sales per day
    low: pd.Series           # likely range
    high: pd.Series
    last_year: pd.Series     # actual net sales 364 days earlier (same weekday), indexed by the forecast dates
    transactions: pd.Series  # forecast transactions per day
    mape: float              # backtest error, % (nan without enough history)
    rel_sd: float
    train_days: int | None = None            # days of history learned from (None: all of it)
    train_start: pd.Timestamp | None = None  # first day learned from
    actual: pd.Series | None = None          # what really sold on the forecast days (NaN where not known yet)
    actual_mape: float = float("nan")        # forecast vs actual, % over days with sales (nan if none known)
    smooth_sales: pd.Series | None = None    # 7-day centred average of `sales` (same total over full weeks)
    smooth_low: pd.Series | None = None      # likely range for that average, from how far off 7-day totals were
    smooth_high: pd.Series | None = None


def smooth(s: pd.Series, days: int = SMOOTH_DAYS) -> pd.Series:
    """A centred moving average: takes out the day-to-day (weekday) swing and keeps the level and turns."""
    return s.rolling(days, center=True, min_periods=1).mean()


def weekly_spread(bt: Backtest, days: int = SMOOTH_DAYS) -> float:
    """Relative spread of the backtest's misses on `days`-day totals (smaller than daily: daily misses partly
    cancel within a week). nan without enough backtest days."""
    e = bt.errors
    if e is None or e.empty:
        return float("nan")
    parts = []
    for _, g in e.sort_index().groupby("origin"):
        tot = g[["f", "a"]].rolling(days, min_periods=days).sum().dropna()
        parts.append((tot["a"] - tot["f"]) / tot["f"].replace(0, np.nan))
    rel = pd.concat(parts).dropna() if parts else pd.Series(dtype=float)
    return float(rel.std()) if len(rel) > 2 else float("nan")


def training_window(s: pd.Series, origin: pd.Timestamp | None = None, train_days: int | None = None) -> pd.Series:
    """The part of `s` a forecast from `origin` learns from: the `train_days` days up to and including `origin`
    (everything up to `origin` when None)."""
    origin = s.index.max() if origin is None else min(pd.Timestamp(origin), s.index.max())
    out = s[s.index <= origin]
    return out[out.index > origin - pd.Timedelta(days=train_days)] if train_days else out


def choose_window(model: str, s: pd.Series, horizon: int) -> tuple[int | None, Backtest]:
    """How much history `model` should learn from: each choice in TRAIN_CHOICES that is shorter than the history
    is backtested on the same recent stretches, and the one that forecast them best wins (ties keep more history).
    Recent shifts (a new menu, a move) favour a short window; terms and holidays need a year or more."""
    fc, span = get_forecaster(model), (s.index.max() - s.index.min()).days + 1
    best = None
    for w in (c for c in TRAIN_CHOICES if c is None or c < span):
        bt = backtest(fc, s, horizon, train_days=w)
        if best is None or (pd.notna(bt.mape) and (pd.isna(best[1].mape) or bt.mape < best[1].mape)):
            best = (w, bt)
    return best


def sales_forecast(daily_all: pd.DataFrame, horizon: int, model: str = DEFAULT_FORECASTER,
                   origin: pd.Timestamp | None = None, train_days: int | str | None = AUTO) -> SalesForecast:
    """Forecast `horizon` days after `origin` (default: the last day of data). The model learns from the last
    `train_days` days before it: AUTO picks the amount that forecast best recently (choose_window), None uses
    all history. With an earlier origin, the days already sold come back as `actual` for comparison."""
    full = daily_all["Net Sales"]
    upto = training_window(full, origin)
    bt_h = min(horizon, MAX_BACKTEST_HORIZON)
    if train_days == AUTO:
        train_days, bt = choose_window(model, upto, bt_h)
    else:
        bt = backtest(get_forecaster(model), upto, bt_h, train_days=train_days)
    s = training_window(upto, None, train_days)
    origin = s.index.max()
    fc = get_forecaster(model)
    f = fc.forecast(s, origin, horizon)
    spread = bt.rel_sd if pd.notna(bt.rel_sd) else FALLBACK_REL_SD
    actual = mark_gaps(full).reindex(f.index)
    known = actual > 0
    fs = smooth(f)
    wk = weekly_spread(bt)
    wk = wk if pd.notna(wk) else spread / np.sqrt(SMOOTH_DAYS)
    return SalesForecast(
        model=model, origin=origin, sales=f,
        low=(f * (1 - BAND_Z * spread)).clip(lower=0), high=f * (1 + BAND_Z * spread),
        last_year=pd.Series(mark_gaps(full).reindex(f.index - pd.Timedelta(days=364)).values, index=f.index),
        transactions=fc.forecast(training_window(daily_all["Transactions"], origin, train_days), origin, horizon),
        mape=bt.mape, rel_sd=bt.rel_sd, train_days=train_days, train_start=s.index.min(), actual=actual,
        actual_mape=float((abs(f[known] - actual[known]) / actual[known]).mean() * 100) if known.any() else float("nan"),
        smooth_sales=fs, smooth_low=(fs * (1 - BAND_Z * wk)).clip(lower=0), smooth_high=fs * (1 + BAND_Z * wk),
    )


def recent_check(daily_all: pd.DataFrame, horizon: int, model: str, train_days: int | None) -> SalesForecast | None:
    """The same forecast made `horizon` days ago, next to what actually sold since: a check anyone can read off
    the chart. None when there isn't enough history before then."""
    last = daily_all.index.max()
    if (last - daily_all.index.min()).days < horizon + 56:
        return None
    return sales_forecast(daily_all, horizon, model, origin=last - pd.Timedelta(days=horizon), train_days=train_days)


def staffing_grid(tx_all: pd.DataFrame, daily_transactions: pd.Series, origin: pd.Timestamp,
                  weeks: int = 8) -> pd.DataFrame:
    """Expected payments per weekday x daypart next week: recent average, adjusted for the coming month's season."""
    t = tx_all[tx_all["Event Type"].eq("Payment") & (tx_all["Day"] > origin - pd.Timedelta(weeks=weeks))]
    n_weeks = t["Day"].dt.to_period("W").nunique() or 1
    grid = t.groupby([t["Day"].dt.day_name(), "Daypart"]).size().unstack(fill_value=0) / n_weeks
    midx = month_index(daily_transactions)
    next_m = (origin + pd.Timedelta(days=4)).month
    adj = midx[next_m] / midx.reindex(t["Day"].dt.month).mean()
    return (grid * adj).reindex(index=WEEKDAYS, columns=DAYPARTS).fillna(0)


def prep_list(items_all: pd.DataFrame, origin: pd.Timestamp, model: str = DEFAULT_FORECASTER, n: int = 8,
              days: int = 7, weeks: int = 8) -> list[tuple[str, float]]:
    """Expected units over the next `days` for the `n` best-selling items of the last `weeks` weeks."""
    fc = get_forecaster(model)
    it = items_all[items_all["Day"] > origin - pd.Timedelta(weeks=weeks)]
    top = it.groupby("Item")["Qty"].sum().nlargest(n).index
    rows = []
    for name in top:
        u = it[it["Item"] == name].groupby("Day")["Qty"].sum()
        u = u.reindex(pd.date_range(origin - pd.Timedelta(weeks=weeks) + pd.Timedelta(days=1), origin), fill_value=0)
        rows.append((name, fc.forecast(u, origin, days).sum()))
    return rows


def compare_models(daily_all: pd.DataFrame, horizon: int = MAX_BACKTEST_HORIZON,
                   models: list[str] | None = None) -> pd.DataFrame:
    """Backtest every forecaster the same way on this business's net sales (last 4 windows of `horizon` days).
    Lower error is better; the seasonal_naive baseline shows what 'no model' achieves."""
    s = daily_all["Net Sales"]
    rows = []
    for name in models or list(FORECASTERS):
        m = get_forecaster(name)
        bt = backtest(m, s, min(horizon, MAX_BACKTEST_HORIZON))
        rows.append({"Model": name, "Backtest error %": bt.mape, "Days scored": len(bt.errors),
                     "Description": m.description})
    return pd.DataFrame(rows).sort_values("Backtest error %", na_position="last").reset_index(drop=True)


def compare_models_cached(ds: dict, horizon: int = MAX_BACKTEST_HORIZON) -> pd.DataFrame:
    """compare_models() remembered on the loaded dataset itself, so it's computed once per data load (a new
    upload produces a new dataset and therefore a fresh comparison)."""
    key = ("compare_models", min(horizon, MAX_BACKTEST_HORIZON))
    memo = ds.setdefault("_memo", {})
    if key not in memo:
        memo[key] = compare_models(ds["daily"], horizon)
    return memo[key]
