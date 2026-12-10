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


INITIAL_TRAIN_DAYS = 365  # every test starts with a year of history to learn from, then walks forward
TEST_WINDOWS = 12         # stretches tested, walking forward from the one-year mark (about a year of checks)
SMOOTH_DAYS = 7  # the smoothed view: a centred 7-day average, so each point covers one of every weekday
HORIZONS = (7, 14, 30, 60, 90)  # forecast lengths offered on the page

# How far past the last day of data a forecast may reach before the page warns about it
STALE_WARN_DAYS = 90     # past this: less reliable, upload newer exports
STALE_FAR_DAYS = 365     # past this: last year's sales for those days aren't in the data either
MAX_LEAD_TEST_DAYS = 365  # the likely range is tested up to this far ahead of the data


@dataclass
class Staleness:
    """How far a forecast reaches past the data it learns from."""
    last_data: pd.Timestamp  # last day with data
    gap_days: int            # days between the last day of data and the forecast's first day (0: the day after)
    reach_days: int          # days from the last day of data to the forecast's last day
    level: str               # "ok", "warn" (past STALE_WARN_DAYS) or "far" (past STALE_FAR_DAYS)


def staleness(last_data: pd.Timestamp, start: pd.Timestamp, end: pd.Timestamp) -> Staleness:
    last_data, start, end = pd.Timestamp(last_data), pd.Timestamp(start), pd.Timestamp(end)
    reach = max((end - last_data).days, 0)
    level = "far" if reach > STALE_FAR_DAYS else "warn" if reach > STALE_WARN_DAYS else "ok"
    return Staleness(last_data, max((start - last_data).days - 1, 0), reach, level)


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
    start: pd.Timestamp | None = None        # first forecast day (the day after origin unless a later start was asked)
    range_tested: bool = True                # False: the likely range couldn't be tested this far ahead of the data
    gap: pd.Series | None = None             # forecast for the days between the last day of data and `start` (empty
                                             # when the forecast starts the day after the data)

    @property
    def lead_days(self) -> int:
        """Days between the last day learned from and the first forecast day (1: the very next day)."""
        return (self.sales.index[0] - self.origin).days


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


def walk_forward(model: str, s: pd.Series, horizon: int, windows: int = TEST_WINDOWS) -> Backtest:
    """Test a model the way it is used: the first test learns from the first year of history; each later one starts
    where the previous ended and learns from everything before it. Up to `windows` stretches of `horizon` days,
    the most recent ones (nothing is tested before a year of history exists)."""
    return backtest(get_forecaster(model), s, horizon, windows=windows, min_history_days=INITIAL_TRAIN_DAYS)


def _at_lead(bt: Backtest, first: int, last: int) -> Backtest:
    """The backtest's misses on days `first`..`last` days after each test's origin: how far off forecasts were when
    made as far ahead of their data as this one is."""
    e = bt.errors
    if e is None or e.empty:
        return bt
    lead = (e.index - pd.DatetimeIndex(e["origin"])).days
    e = e[(lead >= first) & (lead <= last)]
    if len(e) < 14:
        return Backtest(np.nan, np.nan, pd.DataFrame())
    return Backtest((abs(e["f"] - e["a"]) / e["a"]).mean() * 100,
                    ((e["a"] - e["f"]) / e["f"].replace(0, np.nan)).std(), e)


def sales_forecast(daily_all: pd.DataFrame, horizon: int, model: str = DEFAULT_FORECASTER,
                   origin: pd.Timestamp | None = None, train_days: int | None = None,
                   start: pd.Timestamp | None = None) -> SalesForecast:
    """Forecast `horizon` days, learning from all history up to `origin` (default: the last day of data; or the last
    `train_days` days).

    `start` picks the first forecast day instead: on or before the last day of data, the model learns from every day
    before it (and what really sold comes back as `actual`); after it, from all the data, forecasting straight through
    the days not uploaded yet. The likely range and typical miss come from walk-forward tests that start with a year
    of history and are scored as far ahead of their data as this forecast is."""
    full = daily_all["Net Sales"]
    if start is not None:
        start = pd.Timestamp(start).normalize()
        origin = min(start - pd.Timedelta(days=1), full.index.max())
    upto = training_window(full, origin)
    s = training_window(upto, None, train_days)
    origin = s.index.max()
    start = origin + pd.Timedelta(days=1) if start is None else max(start, origin + pd.Timedelta(days=1))
    lead = (start - origin).days          # 1 when the forecast starts the day after the data
    total = lead - 1 + horizon            # days to forecast from the origin to the end of the window
    if lead == 1:
        bt = walk_forward(model, s, min(horizon, MAX_BACKTEST_HORIZON), windows=4)
        tested = True
    else:  # starting later than the next day: test forecasts made this far ahead, scored on the same days ahead
        bt = _at_lead(walk_forward(model, s, min(total, MAX_LEAD_TEST_DAYS), windows=4), lead, total)
        tested = pd.notna(bt.rel_sd)
        if not tested:  # not enough history to test this far ahead: the next-days range, flagged as untested
            bt = walk_forward(model, s, min(horizon, MAX_BACKTEST_HORIZON), windows=4)
    fc = get_forecaster(model)
    raw = fc.forecast(s, origin, total)
    f, gap = raw.iloc[lead - 1:], raw.iloc[:lead - 1]
    spread = bt.rel_sd if pd.notna(bt.rel_sd) else FALLBACK_REL_SD
    actual = mark_gaps(full).reindex(f.index)
    known = actual > 0
    fs = smooth(f)
    wk = weekly_spread(bt)
    wk = wk if pd.notna(wk) else spread / np.sqrt(SMOOTH_DAYS)
    tx = fc.forecast(training_window(daily_all["Transactions"], origin, train_days), origin, total).iloc[lead - 1:]
    return SalesForecast(
        model=model, origin=origin, sales=f,
        low=(f * (1 - BAND_Z * spread)).clip(lower=0), high=f * (1 + BAND_Z * spread),
        last_year=pd.Series(mark_gaps(full).reindex(f.index - pd.Timedelta(days=364)).values, index=f.index),
        transactions=tx,
        mape=bt.mape, rel_sd=bt.rel_sd, train_days=train_days, train_start=s.index.min(), actual=actual,
        actual_mape=float((abs(f[known] - actual[known]) / actual[known]).mean() * 100) if known.any() else float("nan"),
        smooth_sales=fs, smooth_low=(fs * (1 - BAND_Z * wk)).clip(lower=0), smooth_high=fs * (1 + BAND_Z * wk),
        start=start, range_tested=tested, gap=gap,
    )


def extend_through(daily_all: pd.DataFrame, end: pd.Timestamp, model: str = DEFAULT_FORECASTER) -> pd.DataFrame:
    """The daily table carried on to `end` (e.g. today) when the data stops before it: the missing days get forecast
    net sales and transactions (processing fees at the recent fee rate; other columns 0). A "Forecast" column marks
    which days are forecast. Unchanged (plus Forecast=False) when the data already reaches `end`."""
    out = daily_all.assign(Forecast=False)
    last, end = daily_all.index.max(), pd.Timestamp(end).normalize()
    if end <= last:
        return out
    days = (end - last).days
    fc = get_forecaster(model)
    sales = fc.forecast(daily_all["Net Sales"], last, days)
    txns = fc.forecast(daily_all["Transactions"], last, days).reindex(sales.index).fillna(0).round()
    recent = daily_all.tail(90)
    rate = recent["Processing Fees"].sum() / recent["Net Sales"].sum() if recent["Net Sales"].sum() > 0 else 0.0
    fut = pd.DataFrame(0.0, index=sales.index, columns=daily_all.columns)
    fut["Net Sales"], fut["Transactions"], fut["Processing Fees"] = sales, txns, sales * rate
    if "Avg Ticket" in fut:
        fut["Avg Ticket"] = (sales / txns).where(txns > 0)
    fut["Forecast"] = True
    fut.index.name = daily_all.index.name
    return pd.concat([out, fut])


def recent_check(daily_all: pd.DataFrame, horizon: int, model: str, train_days: int | None) -> SalesForecast | None:
    """The same forecast made `horizon` days ago, next to what actually sold since: a check anyone can read off
    the chart. None when there isn't enough history before then."""
    last = daily_all.index.max()
    if (last - daily_all.index.min()).days < horizon + 56:
        return None
    return sales_forecast(daily_all, horizon, model, origin=last - pd.Timedelta(days=horizon), train_days=train_days)


def staffing_grid(tx_all: pd.DataFrame, daily_transactions: pd.Series, origin: pd.Timestamp,
                  weeks: int = 8, start: pd.Timestamp | None = None) -> pd.DataFrame:
    """Expected payments per weekday x daypart in the week from `start` (default: the day after `origin`, the last
    day of data): the last `weeks` weeks of data before it, adjusted for the season of that week's month."""
    if start is not None:
        origin = min(pd.Timestamp(origin), pd.Timestamp(start) - pd.Timedelta(days=1))
    t = tx_all[tx_all["Event Type"].eq("Payment") & (tx_all["Day"] > origin - pd.Timedelta(weeks=weeks))
               & (tx_all["Day"] <= origin)]
    n_weeks = t["Day"].dt.to_period("W").nunique() or 1
    grid = t.groupby([t["Day"].dt.day_name(), "Daypart"]).size().unstack(fill_value=0) / n_weeks
    midx = month_index(daily_transactions)
    start = origin + pd.Timedelta(days=1) if start is None else pd.Timestamp(start)
    next_m = (start + pd.Timedelta(days=3)).month
    adj = midx[next_m] / midx.reindex(t["Day"].dt.month).mean()
    return (grid * adj).reindex(index=WEEKDAYS, columns=DAYPARTS).fillna(0)


def prep_list(items_all: pd.DataFrame, origin: pd.Timestamp, model: str = DEFAULT_FORECASTER, n: int = 8,
              days: int = 7, weeks: int = 8, start: pd.Timestamp | None = None) -> list[tuple[str, float]]:
    """Expected units over the `days` from `start` (default: the day after `origin`, the last day of data) for the
    `n` best-selling items of the last `weeks` weeks of data, each forecast from all of its sales history."""
    fc = get_forecaster(model)
    if start is not None:
        origin = min(pd.Timestamp(origin), pd.Timestamp(start) - pd.Timedelta(days=1))
    start = origin + pd.Timedelta(days=1) if start is None else pd.Timestamp(start)
    lead = (start - origin).days
    upto = items_all[items_all["Day"] <= origin]
    it = upto[upto["Day"] > origin - pd.Timedelta(weeks=weeks)]
    top = it.groupby("Item")["Qty"].sum().nlargest(n).index
    days_all = pd.date_range(upto["Day"].min(), origin)
    rows = []
    for name in top:
        u = upto[upto["Item"] == name].groupby("Day")["Qty"].sum().reindex(days_all, fill_value=0)
        rows.append((name, fc.forecast(u, origin, lead - 1 + days).iloc[lead - 1:].sum()))
    return rows


def compare_models(daily_all: pd.DataFrame, horizon: int = MAX_BACKTEST_HORIZON,
                   models: list[str] | None = None) -> pd.DataFrame:
    """Every forecaster tested the same way on this business's net sales (walk_forward: a year of history first,
    then month by month), most accurate first. The page shows the name and description; the error stays in the
    table for the API and for ordering."""
    s = daily_all["Net Sales"]
    rows = []
    for name in models or list(FORECASTERS):
        bt = walk_forward(name, s, min(horizon, MAX_BACKTEST_HORIZON))
        rows.append({"Model": name, "Backtest error %": bt.mape, "Days scored": len(bt.errors),
                     "Description": get_forecaster(name).description})
    return pd.DataFrame(rows).sort_values("Backtest error %", na_position="last").reset_index(drop=True)


def compare_models_cached(ds: dict, horizon: int = MAX_BACKTEST_HORIZON) -> pd.DataFrame:
    """compare_models() remembered on the loaded dataset itself, so it's computed once per data load (a new
    upload produces a new dataset and therefore a fresh comparison)."""
    key = ("compare_models", min(horizon, MAX_BACKTEST_HORIZON))
    memo = ds.setdefault("_memo", {})
    if key not in memo:
        memo[key] = compare_models(ds["daily"], horizon)
    return memo[key]
