"""Items page data: per-item sales and estimated margin, low-margin flags, category share, item trends.

Square exports carry no costs, so margin uses an estimated cost % per category (DEFAULT_COST_PCT unless edited).
"""

from __future__ import annotations

from datetime import date

import pandas as pd

DEFAULT_COST_PCT = 30.0
NO_CATEGORY = "(none)"


def with_category_labels(items: pd.DataFrame) -> pd.DataFrame:
    """Items with a blank Category shown as '(none)'."""
    return items.assign(Category=items["Category"].replace("", NO_CATEGORY))


def cost_table(categories: list[str], current: pd.DataFrame | None = None) -> pd.DataFrame:
    """The cost % table (Category, Cost %), keeping edited values and adding new categories at the default."""
    if current is None:
        return pd.DataFrame({"Category": categories, "Cost %": [DEFAULT_COST_PCT] * len(categories)})
    missing = [c for c in categories if c not in set(current["Category"])]
    if missing:
        current = pd.concat([current, pd.DataFrame({"Category": missing, "Cost %": [DEFAULT_COST_PCT] * len(missing)})],
                            ignore_index=True)
    return current


def item_table(items: pd.DataFrame, cost: pd.DataFrame) -> pd.DataFrame:
    """One row per item sold: Category, Units, Gross, Discounts, Net, Avg price, Est. cost, Est. margin,
    Margin / unit, and Flag = sells well (top-quartile units) but earns little (bottom-quartile margin per unit)."""
    it = with_category_labels(items)
    cost_map = dict(zip(cost["Category"], cost["Cost %"].fillna(DEFAULT_COST_PCT) / 100))
    tbl = it.groupby(["Item"]).agg(Category=("Category", lambda s: s.mode().iat[0]), Units=("Qty", "sum"),
                                   Gross=("Gross Sales", "sum"), Discounts=("Discounts", "sum"),
                                   Net=("Net Sales", "sum")).reset_index()
    tbl = tbl[tbl["Units"] > 0]
    tbl["Avg price"] = tbl["Net"] / tbl["Units"]
    tbl["Est. cost"] = tbl["Net"] * tbl["Category"].map(cost_map).fillna(DEFAULT_COST_PCT / 100)
    tbl["Est. margin"] = tbl["Net"] - tbl["Est. cost"]
    tbl["Margin / unit"] = tbl["Est. margin"] / tbl["Units"]
    u_hi = tbl["Units"].quantile(0.75)
    m_lo = tbl.loc[tbl["Units"] >= u_hi, "Margin / unit"].quantile(0.25)
    tbl["Flag"] = (tbl["Units"] >= u_hi) & (tbl["Margin / unit"] <= m_lo)
    return tbl


def category_share(tbl: pd.DataFrame, top: int = 5) -> pd.Series:
    """Item net sales by category, largest `top` plus Other."""
    cat = tbl.groupby("Category")["Net"].sum().sort_values(ascending=False)
    big = cat.head(top)
    if len(cat) > top:
        big = pd.concat([big, pd.Series({"Other": cat.iloc[top:].sum()})])
    return big


def flagged(tbl: pd.DataFrame, n: int = 6) -> pd.DataFrame:
    return tbl[tbl["Flag"]].sort_values("Units", ascending=False).head(n)


def item_trend(items: pd.DataFrame, picks: list[str], start: date, end: date, window: int) -> pd.DataFrame:
    """Daily units per picked item (columns), rolling `window`-day average, every day in [start, end]."""
    it = items[items["Item"].isin(picks)]
    tr = it.groupby(["Day", "Item"])["Qty"].sum().unstack(fill_value=0)
    return tr.reindex(pd.date_range(start, end), fill_value=0).rolling(window, min_periods=1).mean()
