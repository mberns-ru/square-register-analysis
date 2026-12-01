"""Seasonality page data: seasonal index, year-over-year months, weekday x hour heatmap, daypart mix."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from services.ml.seasonal_blend import month_index
from utils.constants import DAYPARTS, WEEKDAYS


@dataclass
class SeasonalitySummary:
    month_index: pd.Series      # 1..12 -> index (1.0 = typical month)
    peak_month: int
    low_month: int
    best_weekday: str | None    # by average net sales per open day in the selected period
    best_weekday_avg: float | None
    top_daypart: str
    top_daypart_share: float    # 0..1 of the selected period's net sales


def summary(daily_all: pd.DataFrame, daily: pd.DataFrame, tx: pd.DataFrame) -> SeasonalitySummary:
    midx = month_index(daily_all["Net Sales"])
    wd = daily[daily["Transactions"] > 0]
    wdm = wd.groupby(wd.index.day_of_week)["Net Sales"].mean()
    dp = tx.groupby("Daypart")["Net Sales"].sum().reindex(DAYPARTS).fillna(0)
    return SeasonalitySummary(
        month_index=midx, peak_month=midx.idxmax(), low_month=midx.idxmin(),
        best_weekday=WEEKDAYS[wdm.idxmax()] if not wdm.empty else None,
        best_weekday_avg=wdm.max() if not wdm.empty else None,
        top_daypart=dp.idxmax(), top_daypart_share=dp.max() / dp.sum(),
    )


def monthly_sales(daily_all: pd.DataFrame) -> pd.Series:
    """Net sales per month (month start index), without a partial final month."""
    s = daily_all["Net Sales"]
    mon = s.resample("MS").sum()
    if not s.index.max().is_month_end:
        mon = mon.iloc[:-1]
    return mon


def weekday_hour(tx: pd.DataFrame, start: date, end: date, min_share: float = 0.002) -> pd.DataFrame:
    """Average net sales per week by weekday (rows 0=Mon..6) and hour (columns), dropping near-empty hours."""
    t = tx.dropna(subset=["Hour"])
    weeks = max(1, (pd.Timestamp(end) - pd.Timestamp(start)).days / 7)
    g = t.groupby([t["Day"].dt.day_of_week, "Hour"])["Net Sales"].sum().unstack(fill_value=0) / weeks
    g = g.reindex(range(7)).fillna(0)
    return g.loc[:, g.sum() > g.values.sum() * min_share]


def daypart_mix_by_month(tx_all: pd.DataFrame, end: date, months: int = 12) -> pd.DataFrame:
    """Share of net sales (%) by daypart for each of the last `months` months up to `end`."""
    first = pd.Timestamp(end).to_period("M").start_time - pd.DateOffset(months=months - 1)
    t = tx_all[(tx_all["Day"] >= first) & (tx_all["Day"] <= pd.Timestamp(end))]
    g = t.groupby([t["Day"].dt.to_period("M").dt.start_time, "Daypart"])["Net Sales"].sum().unstack(fill_value=0)
    g = g.reindex(columns=DAYPARTS).fillna(0)
    return g.div(g.sum(axis=1), axis=0) * 100
