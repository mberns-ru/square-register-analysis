"""Forecast page data: sales forecast with a likely range, staffing grid and prep list."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from services.ml.base import backtest, mark_gaps
from services.ml.registry import DEFAULT_FORECASTER, FORECASTERS, get_forecaster
from services.ml.seasonal_blend import month_index
from utils.constants import DAYPARTS, WEEKDAYS

BAND_Z = 1.28          # ~80% likely range
FALLBACK_REL_SD = 0.15  # band width when there isn't enough history to backtest
MAX_BACKTEST_HORIZON = 28


@dataclass
class SalesForecast:
    model: str
    origin: pd.Timestamp     # last day of data; the forecast starts the day after
    sales: pd.Series         # forecast net sales per day
    low: pd.Series           # likely range
    high: pd.Series
    last_year: pd.Series     # actual net sales 364 days earlier (same weekday), indexed by the forecast dates
    transactions: pd.Series  # forecast transactions per day
    mape: float              # backtest error, % (nan without enough history)
    rel_sd: float


def sales_forecast(daily_all: pd.DataFrame, horizon: int, model: str = DEFAULT_FORECASTER) -> SalesForecast:
    s = daily_all["Net Sales"]
    origin = s.index.max()
    fc = get_forecaster(model)
    f = fc.forecast(s, origin, horizon)
    bt = backtest(fc, s, min(horizon, MAX_BACKTEST_HORIZON))
    spread = bt.rel_sd if pd.notna(bt.rel_sd) else FALLBACK_REL_SD
    return SalesForecast(
        model=model, origin=origin, sales=f,
        low=(f * (1 - BAND_Z * spread)).clip(lower=0), high=f * (1 + BAND_Z * spread),
        last_year=pd.Series(mark_gaps(s).reindex(f.index - pd.Timedelta(days=364)).values, index=f.index),
        transactions=fc.forecast(daily_all["Transactions"], origin, horizon),
        mape=bt.mape, rel_sd=bt.rel_sd,
    )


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
