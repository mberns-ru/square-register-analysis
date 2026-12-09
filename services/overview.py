"""Overview page data: headline figures, sales calendar, trends and mixes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from services.expenses import daily_allocation
from services.ml.base import mark_gaps
from utils.constants import WEEKDAYS
from utils.dates import filter_range, prior_range


@dataclass
class Headline:
    net: float
    transactions: float
    prior_net: float
    prior_transactions: float
    expenses_total: float          # operating expenses allocated to the period
    profit: float                  # net - processing fees - expenses
    prior: pd.DataFrame            # daily rows of the equally long period before
    last_year: pd.DataFrame        # daily rows of the same dates one year earlier
    last_year_start: pd.Timestamp
    expenses: pd.DataFrame         # daily allocation, one column per category


def headline(daily: pd.DataFrame, daily_all: pd.DataFrame, start: date, end: date,
             expense_book: pd.DataFrame) -> Headline:
    ps, pe = prior_range(start, end)
    prior = filter_range(daily_all, ps, pe)
    ly_s, ly_e = (pd.Timestamp(start) - pd.DateOffset(years=1)), (pd.Timestamp(end) - pd.DateOffset(years=1))
    last_year = filter_range(daily_all, ly_s.date(), ly_e.date())
    if not last_year.empty:  # months never uploaded are missing, not days without sales (so no $0 trend line)
        last_year = last_year.assign(**{"Net Sales": mark_gaps(daily_all["Net Sales"]).reindex(last_year.index)})
    net, txns = daily["Net Sales"].sum(), daily["Transactions"].sum()
    exp = daily_allocation(expense_book, start, end)
    exp_total = float(exp.values.sum()) if not exp.empty else 0.0
    return Headline(net=net, transactions=txns, prior_net=prior["Net Sales"].sum(),
                    prior_transactions=prior["Transactions"].sum(), expenses_total=exp_total,
                    profit=net - daily["Processing Fees"].sum() - exp_total, prior=prior, last_year=last_year,
                    last_year_start=ly_s, expenses=exp)


@dataclass
class CalendarMonth:
    sales: pd.Series               # net sales per day of that month (days present in the data)
    best: pd.Timestamp | None      # highest open day
    worst: pd.Timestamp | None     # lowest open day (needs at least two open days)
    best_value: float | None
    worst_value: float | None
    max_value: float               # for scaling the day bars


def calendar_month(daily_all: pd.DataFrame, year: int, month: int) -> CalendarMonth:
    s = daily_all["Net Sales"]
    m = s[(s.index.year == year) & (s.index.month == month)]
    open_days = m[m > 0]
    best = open_days.idxmax() if not open_days.empty else None
    worst = open_days.idxmin() if len(open_days) > 1 else None
    return CalendarMonth(sales=m, best=best, worst=worst,
                         best_value=open_days.max() if best is not None else None,
                         worst_value=open_days.min() if worst is not None else None,
                         max_value=open_days.max() if not open_days.empty else 1)


def day_value(cm: CalendarMonth, day: pd.Timestamp) -> float:
    return cm.sales.get(day, np.nan)


def rolling(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window, min_periods=1).mean()


def last_year_trend(last_year: pd.DataFrame, window: int) -> pd.Series:
    """Last year's rolling net sales shifted forward a year, to overlay on this period."""
    ly = rolling(last_year["Net Sales"], window)
    ly.index = ly.index + pd.DateOffset(years=1)
    return ly


def category_mix_by_month(items: pd.DataFrame, months: int = 4, top: int = 4) -> tuple[pd.DataFrame, list[str]]:
    """Net sales by month (rows) and category (columns; the `top` categories plus Other), last `months` months."""
    it = items.assign(M=items["Day"].dt.to_period("M").dt.start_time)
    keep = sorted(it["M"].unique())[-months:]
    it = it[it["M"].isin(keep)]
    top_cats = it.groupby("Category")["Net Sales"].sum().nlargest(top).index
    it = it.assign(Cat=it["Category"].where(it["Category"].isin(top_cats), "Other"))
    pv = it.pivot_table(index="M", columns="Cat", values="Net Sales", aggfunc="sum").fillna(0)
    return pv, [*top_cats, "Other"]


def weekday_average(daily: pd.DataFrame) -> pd.Series:
    """Average net sales per open day, Monday..Sunday."""
    o = daily[daily["Transactions"] > 0]
    return o.groupby(o.index.day_name())["Net Sales"].mean().reindex(WEEKDAYS)


def top_categories(items: pd.DataFrame) -> pd.Series:
    """Positive category net sales, largest first ('' shown as '(none)')."""
    c = items.groupby(items["Category"].replace("", "(none)"))["Net Sales"].sum()
    return c[c > 0].sort_values(ascending=False)


@dataclass
class Pace:
    ratio: float          # this period's net sales / the comparison
    vs_last_year: bool    # True: compared with the same days last year; False: with the prior period
    comparison: float


def pace(h: Headline) -> Pace:
    ly_net = h.last_year["Net Sales"].sum()
    if ly_net > 0:
        return Pace(h.net / ly_net, True, ly_net)
    return Pace(h.net / h.prior_net if h.prior_net else 0, False, h.prior_net)


def hourly_sales(tx: pd.DataFrame) -> pd.Series:
    hr = tx.dropna(subset=["Hour"]).groupby("Hour")["Net Sales"].sum()
    return hr[hr > 0]


def monthly_by_year(daily_all: pd.DataFrame, years: list[int]) -> dict[int, pd.Series]:
    mon = daily_all["Net Sales"].resample("MS").sum()
    return {y: mon[mon.index.year == y] for y in years}


def _payments(tx: pd.DataFrame) -> pd.DataFrame:
    return tx[tx["Event Type"].eq("Payment")]


def dining_mix(tx: pd.DataFrame, min_share: float = 0.03) -> list[tuple[str, int]]:
    """Payments by dining option; options under `min_share` are grouped as Other."""
    opt = _payments(tx)["Dining Option"].replace({"": "Not set", "For Here, To Go": "Mixed",
                                                  "To Go, For Here": "Mixed"})
    vc = opt.value_counts()
    main = vc[vc / vc.sum() >= min_share]
    return list(main.items()) + ([("Other", int(vc.sum() - main.sum()))] if vc.sum() > main.sum() else [])


def tender_mix(tx: pd.DataFrame) -> list[tuple[str, float]]:
    """Amount collected by Card, Cash and Other (gift card, Cash App, other tender), omitting zeros."""
    pay = _payments(tx)
    card_amt = pay["Card"].clip(lower=0).sum() if "Card" in pay else 0
    cash_amt = pay["Cash"].clip(lower=0).sum() if "Cash" in pay else 0
    other = sum(pay[c].clip(lower=0).sum() for c in ["Square Gift Card", "Other Tender", "Cash App"] if c in pay)
    return [(k, v) for k, v in [("Card", card_amt), ("Cash", cash_amt), ("Other", other)] if v > 0]
