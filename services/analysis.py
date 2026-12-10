"""Multi-step analysis tools for the AI analyst, plus the dataset description it is prompted with.

These sit beside the approved metric functions in services/metrics.py and are registered the same way, so the
model can chain them over several rounds: correlations between daily series, what drives sales (weekday, season,
trend), menu engineering, items bought together, demand grids for staffing, and price what-ifs. Each returns
aggregates only, never raw rows.

describe() summarises the dataset's shape (columns, date range, counts, the names of items and categories) without
any sales figures, so the model can plan an analysis without being sent the data.
"""

from __future__ import annotations

from itertools import combinations

import numpy as np
import pandas as pd

from services import sandbox
from services.metrics import Metrics, approved
from utils.constants import DAYPARTS, DIMENSIONS, METRICS, WEEKDAYS

_DATE = {"type": "string", "description": "ISO date YYYY-MM-DD (inclusive)"}
CALENDAR = ["weekend", "day_of_week", "month_of_year", "trend"]
_SERIES_HELP = (f"A daily series: one of {METRICS}, 'item:<item name>' or 'category:<category name>' (units sold), "
                f"or a calendar feature {CALENDAR}.")
_CAL_DIMS = {"day", "week", "month", "weekday"}  # dimensions that are a property of the day itself


# helpers -------------------------------------------------------------------------------------------------------
def _trading_days(m: Metrics, start, end) -> pd.DatetimeIndex:
    """Days in the range with at least one payment: days the shop was closed or that weren't uploaded drop out."""
    t = m._tx(start, end)
    if t.empty:
        return pd.DatetimeIndex([])
    return pd.DatetimeIndex(sorted(t.loc[t["Event Type"].eq("Payment"), "Day"].unique()))


def _series(m: Metrics, spec: str, start, end, days: pd.DatetimeIndex) -> pd.Series:
    """One value per trading day for a series spec (see _SERIES_HELP)."""
    if spec in METRICS:
        s = m.metric_by(spec, start, end, "day").set_index("day")[spec]
    elif spec.startswith(("item:", "category:")):
        col, name = spec.split(":", 1)
        it = m._items(start, end)
        col = "Item" if col == "item" else "Category"
        if it.empty or not it[col].eq(name).any():
            raise ValueError(f"no {col.lower()} called {name!r} in that range")
        s = it[it[col].eq(name)].groupby("Day")["Qty"].sum()
    elif spec == "weekend":
        s = pd.Series((days.day_of_week >= 5).astype(float), index=days)
    elif spec == "day_of_week":
        s = pd.Series(days.day_of_week.astype(float), index=days)
    elif spec == "month_of_year":
        s = pd.Series(days.month.astype(float), index=days)
    elif spec == "trend":
        s = pd.Series(((days - days.min()).days if len(days) else []), index=days, dtype=float)
    else:
        raise ValueError(f"unknown series {spec!r}. {_SERIES_HELP}")
    s.index = pd.DatetimeIndex(s.index)
    return s.reindex(days).fillna(0.0).astype(float)


def _grain(s: pd.Series, grain: str, how: str = "sum") -> pd.Series:
    if grain == "day":
        return s
    if grain != "week":
        raise ValueError("grain must be 'day' or 'week'")
    g = s.groupby(s.index.to_period("W-SUN").start_time)
    return g.mean() if how == "mean" else g.sum()


def _strength(r: float) -> str:
    a = abs(r)
    word = "none" if a < 0.1 else "weak" if a < 0.3 else "moderate" if a < 0.5 else "strong" if a < 0.7 else \
        "very strong"
    return word if word == "none" else f"{word} {'positive' if r > 0 else 'negative'}"


def _key(m: Metrics, df: pd.DataFrame, by: str):
    if by not in DIMENSIONS:
        raise ValueError(f"unknown dimension {by!r}; use one of {DIMENSIONS}")
    return m._key(df, by)


def _values(m: Metrics, metric: str, start, end, keys: list[str]) -> pd.Series:
    """Metric summed over one or more dimensions (the two-dimension sibling of Metrics.metric_by)."""
    if metric not in METRICS:
        raise ValueError(f"unknown metric {metric!r}; use one of {METRICS}")
    if metric == "units" or {"category", "item"} & set(keys):
        df = m._items(start, end)
        if df.empty:
            return pd.Series(dtype=float)
        ks = [_key(m, df, k) for k in keys]
        if metric == "transactions":
            return df.groupby(ks, observed=True)["Transaction ID"].nunique().astype(float)
        if metric == "avg_ticket":
            raise ValueError("avg_ticket can't be split by item or category; use net_sales or units")
        col = {"units": "Qty", "gross_sales": "Gross Sales", "discounts": "Discounts"}.get(metric, "Net Sales")
        v = df.groupby(ks, observed=True)[col].sum()
        return -v if metric == "discounts" else v
    df = m._tx(start, end)
    if df.empty:
        return pd.Series(dtype=float)
    pay = df["Event Type"].eq("Payment")
    ks = [_key(m, df, k) for k in keys]
    g = lambda s: s.groupby(ks, observed=True).sum()  # noqa: E731
    if metric == "avg_ticket":
        return g(df["Net Sales"].where(pay, 0)) / g(pay.astype(int)).replace(0, np.nan)
    return {"net_sales": lambda: g(df["Net Sales"]),
            "gross_sales": lambda: g(df["Gross Sales"].where(pay, 0)),
            "transactions": lambda: g(pay.astype(float)),
            "tips": lambda: g(df["Tip"]),
            "discounts": lambda: -g(df["Discounts"]),
            "refunds": lambda: -g(df["Net Sales"].where(~pay, 0))}[metric]()


def _days_per(m: Metrics, days: pd.DatetimeIndex, dims: list[str]) -> pd.Series | int:
    """How many trading days fall in each bucket of the calendar dimensions among `dims` (for per-day averages)."""
    cal = [d for d in dims if d in _CAL_DIMS]
    if not cal:
        return len(days)
    frame = pd.DataFrame({"Day": days})
    return frame.groupby([m._key(frame, d) for d in cal], observed=True).size().rename_axis(cal)


# approved analysis tools -------------------------------------------------------------------------------------
@approved("Correlation between daily (or weekly) series over a date range, e.g. does discounting move net sales, do "
          "two items sell together day to day, is a metric trending. Gives Pearson r, Spearman rho, the number of "
          "periods and a plain-words strength for every pair. Correlation is not causation. " + _SERIES_HELP,
          start=_DATE, end=_DATE,
          series={"type": "array", "items": {"type": "string"}, "description": "2 to 8 series specs"},
          grain={"type": "string", "enum": ["day", "week"]},
          lag_days={"type": "integer", "description": "Compare each series with the later ones shifted this many "
                                                      "days later (0 = same day). Day grain only."})
def correlations(m: Metrics, start, end, series, grain="day", lag_days=0) -> pd.DataFrame:
    series = list(dict.fromkeys(series or []))
    if not 2 <= len(series) <= 8:
        raise ValueError("give between 2 and 8 different series")
    days = _trading_days(m, start, end)
    if len(days) < 8:
        raise ValueError("fewer than 8 trading days in that range; widen it")
    cal = {s: s in CALENDAR for s in series}
    data = {s: _grain(_series(m, s, start, end, days), grain, "mean" if cal[s] else "sum") for s in series}
    lag = int(lag_days or 0)
    if lag and grain != "day":
        raise ValueError("lag_days needs grain 'day'")
    rows = []
    for a, b in combinations(series, 2):
        x, y = data[a], data[b].shift(-lag) if lag else data[b]
        pair = pd.DataFrame({"x": x, "y": y}).dropna()
        if len(pair) < 8 or pair["x"].std() == 0 or pair["y"].std() == 0:
            r = rho = float("nan")
        else:
            r, rho = pair["x"].corr(pair["y"]), pair["x"].corr(pair["y"], method="spearman")
        rows.append({"x": a, "y": b + (f" (+{lag}d)" if lag else ""), "pearson_r": round(r, 3),
                     "spearman_rho": round(rho, 3), "periods": len(pair),
                     "strength": "not enough variation" if np.isnan(r) else _strength(r)})
    out = pd.DataFrame(rows)
    return out.reindex(out["pearson_r"].abs().sort_values(ascending=False, na_position="last").index) \
        .reset_index(drop=True)


@approved("What drives a daily metric: fits one regression over trading days with the day of the week, the month "
          "(when the range spans 2+ months) and a linear trend, and returns each factor's effect against a Monday "
          "baseline, the trend per 30 days, and R² (how much of the day-to-day variation those factors explain).",
          metric={"type": "string", "enum": METRICS}, start=_DATE, end=_DATE)
def sales_drivers(m: Metrics, metric, start, end) -> dict:
    days = _trading_days(m, start, end)
    if len(days) < 21:
        raise ValueError("needs at least 21 trading days; widen the range")
    y = _series(m, metric, start, end, days).to_numpy()
    cols = {"baseline (Monday)": np.ones(len(days)),
            "trend per 30 days": (days - days.min()).days.to_numpy() / 30.0}
    for i, wd in enumerate(WEEKDAYS[1:], start=1):
        if (days.day_of_week == i).any():
            cols[wd] = (days.day_of_week == i).astype(float)
    months = sorted(set(days.month))
    if len(months) >= 2:
        names = pd.Timestamp(2000, 1, 1)
        for mo in months[1:]:
            cols[f"{names.replace(month=mo):%B} vs {names.replace(month=months[0]):%B}"] = \
                (days.month == mo).astype(float)
    X = np.column_stack(list(cols.values()))
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    fit = X @ beta
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r2 = 1 - float(((y - fit) ** 2).sum()) / ss_tot if ss_tot else 0.0
    effects = pd.DataFrame({"factor": list(cols), "effect": np.round(beta, 2)})
    wd = effects[effects["factor"].isin(WEEKDAYS)]
    return {"metric": metric, "trading_days": len(days), "average_per_day": round(float(y.mean()), 2),
            "r_squared": round(r2, 3),
            "strongest_weekday": wd.loc[wd["effect"].idxmax(), "factor"] if not wd.empty else None,
            "weakest_weekday": wd.loc[wd["effect"].idxmin(), "factor"] if not wd.empty else None,
            "effects": effects}


@approved("Two-way breakdown of a metric, e.g. transactions by weekday x hour (for staffing), category share by "
          "daypart, item units by month. value='average_per_day' divides by the trading days in each bucket; "
          "'share_of_row' gives each column's % of its row.",
          metric={"type": "string", "enum": METRICS}, start=_DATE, end=_DATE,
          rows={"type": "string", "enum": DIMENSIONS}, columns={"type": "string", "enum": DIMENSIONS},
          value={"type": "string", "enum": ["total", "average_per_day", "share_of_row"]},
          top={"type": "integer", "description": "For item/category rows, keep only the top N (default 15)"})
def metric_cross(m: Metrics, metric, start, end, rows, columns, value="total", top=15) -> pd.DataFrame:
    if rows == columns:
        raise ValueError("rows and columns must be different dimensions")
    v = _values(m, metric, start, end, [rows, columns])
    if v.empty:
        return pd.DataFrame()
    v.index.names = [rows, columns]
    if value == "average_per_day":
        if metric == "avg_ticket":
            raise ValueError("avg_ticket is already an average; use value='total'")
        per = _days_per(m, _trading_days(m, start, end), [rows, columns])
        if isinstance(per, pd.Series):
            per = per.reindex(v.index.droplevel([d for d in (rows, columns) if d not in per.index.names]))
        v = v / np.asarray(per, dtype=float)
    t = v.unstack(columns).fillna(0)
    if rows in ("item", "category"):
        t = t.loc[t.sum(axis=1).sort_values(ascending=False).index[:int(top or 15)]]
    if value == "share_of_row":
        t = t.div(t.sum(axis=1).replace(0, np.nan), axis=0) * 100
    t = t.round(2 if value != "share_of_row" else 1)
    t.columns = [str(c.date()) if isinstance(c, pd.Timestamp) else str(c) for c in t.columns]
    t.index = [str(i.date()) if isinstance(i, pd.Timestamp) else str(i) for i in t.index]
    return t.reset_index(names=rows)


@approved("Menu engineering: classifies each item by popularity (units vs the 70% rule) and average selling price "
          "(vs the menu's weighted average) into Star (popular, high price), Plowhorse (popular, low price), Puzzle "
          "(unpopular, high price) and Dog (unpopular, low price). Price stands in for margin: there are no item "
          "costs in the data.",
          start=_DATE, end=_DATE, category={"type": "string", "description": "Optional: only this category"})
def menu_engineering(m: Metrics, start, end, category=None) -> dict:
    it = m._items(start, end)
    it = it[it["Event Type"].eq("Payment")] if not it.empty else it
    if category:
        it = it[it["Category"].eq(category)]
    it = it[it["Qty"] > 0] if not it.empty else it
    if it.empty or it["Item"].nunique() < 2:
        raise ValueError("needs at least two items sold in that range")
    t = it.groupby("Item").agg(Category=("Category", "first"), Units=("Qty", "sum"),
                               **{"Net Sales": ("Net Sales", "sum")})
    t["Avg Price"] = (t["Net Sales"] / t["Units"]).round(2)
    t["Mix %"] = (t["Units"] / t["Units"].sum() * 100).round(1)
    pop_cut = 70.0 / len(t)
    price_cut = float(t["Net Sales"].sum() / t["Units"].sum())
    popular, pricey = t["Mix %"] >= pop_cut, t["Avg Price"] >= price_cut
    t["Class"] = np.select([popular & pricey, popular & ~pricey, ~popular & pricey], ["Star", "Plowhorse", "Puzzle"],
                           "Dog")
    t = t.sort_values("Net Sales", ascending=False).round(2).reset_index()
    return {"items": len(t), "popularity_cutoff_mix_pct": round(pop_cut, 2),
            "price_cutoff": round(price_cut, 2), "counts": t["Class"].value_counts().to_dict(),
            "net_sales_by_class": t.groupby("Class")["Net Sales"].sum().round(2).to_dict(), "table": t.head(40)}


@approved("Items bought together in the same transaction (market-basket analysis): for each pair, how many baskets "
          "had both, support (% of multi-item baskets), confidence each way, and lift (>1 means bought together more "
          "than chance). Give `item` to see only what goes with that item.",
          start=_DATE, end=_DATE, item={"type": "string", "description": "Optional: one item's companions only"},
          n={"type": "integer"}, min_count={"type": "integer", "description": "Ignore pairs seen fewer times"},
          rank_by={"type": "string", "enum": ["lift", "count"]})
def basket_pairs(m: Metrics, start, end, item=None, n=10, min_count=5, rank_by="lift") -> dict:
    it = m._items(start, end)
    it = it[it["Event Type"].eq("Payment") & (it["Qty"] > 0)] if not it.empty else it
    if it.empty:
        raise ValueError("no item sales in that range")
    baskets = it[["Transaction ID", "Item"]].drop_duplicates()
    size = baskets.groupby("Transaction ID").size()
    baskets = baskets[baskets["Transaction ID"].isin(size[size >= 2].index)]
    n_baskets = int(baskets["Transaction ID"].nunique())
    if n_baskets == 0:
        return {"baskets_with_2plus_items": 0, "pairs": pd.DataFrame()}
    common = baskets["Item"].value_counts().head(80).index  # bounds the pair count on big menus
    if item:
        if not baskets["Item"].eq(item).any():
            raise ValueError(f"{item!r} never shared a basket with another item in that range")
        common = common.union([item])
    b = baskets[baskets["Item"].isin(common)]
    pairs = b.merge(b, on="Transaction ID")
    pairs = pairs[pairs["Item_x"] < pairs["Item_y"]]
    if item:
        pairs = pairs[pairs["Item_x"].eq(item) | pairs["Item_y"].eq(item)]
    counts = pairs.groupby(["Item_x", "Item_y"]).size().rename("Together").reset_index()
    counts = counts[counts["Together"] >= int(min_count if min_count is not None else 5)]
    freq = baskets["Item"].value_counts()
    fa, fb = counts["Item_x"].map(freq), counts["Item_y"].map(freq)
    counts["Support %"] = (counts["Together"] / n_baskets * 100).round(2)
    counts["A→B confidence %"] = (counts["Together"] / fa * 100).round(1)
    counts["B→A confidence %"] = (counts["Together"] / fb * 100).round(1)
    counts["Lift"] = (counts["Together"] * n_baskets / (fa * fb)).round(2)
    key = "Lift" if rank_by == "lift" else "Together"
    out = counts.sort_values([key, "Together"], ascending=False).head(int(n or 10))
    return {"baskets_with_2plus_items": n_baskets, "share_of_all_baskets_pct":
            round(n_baskets / max(it["Transaction ID"].nunique(), 1) * 100, 1),
            "pairs": out.rename(columns={"Item_x": "Item A", "Item_y": "Item B"}).reset_index(drop=True)}


@approved("Price what-if for one item: revenue and units if its price changed by price_change_pct, under a "
          "constant price elasticity. When the item's own weekly price varied enough, also estimates its elasticity "
          "from the data (log-log fit); otherwise uses the given elasticity (default -1.0) and shows -0.5/-1/-1.5 "
          "for comparison. A model-based estimate, not a forecast.",
          item={"type": "string"}, start=_DATE, end=_DATE, price_change_pct={"type": "number"},
          elasticity={"type": "number", "description": "Assumed % change in units per 1% price change (negative)"})
def price_scenario(m: Metrics, item, start, end, price_change_pct, elasticity=-1.0) -> dict:
    it = m._items(start, end)
    it = it[it["Event Type"].eq("Payment") & it["Item"].eq(item) & (it["Qty"] > 0)] if not it.empty else it
    if it.empty:
        raise ValueError(f"no sales of {item!r} in that range")
    units, sales = float(it["Qty"].sum()), float(it["Net Sales"].sum())
    price = sales / units
    wk = it.groupby(it["Day"].dt.to_period("W-SUN"))[["Qty", "Net Sales"]].sum()
    wk = wk[wk["Qty"] > 0]
    wk_price = wk["Net Sales"] / wk["Qty"]
    estimated = None
    if len(wk) >= 8 and wk_price.std() / wk_price.mean() > 0.03 and (wk["Net Sales"] > 0).all():
        slope = np.polyfit(np.log(wk_price), np.log(wk["Qty"]), 1)[0]
        estimated = round(float(slope), 2)
    pct = float(price_change_pct) / 100

    def scenario(e: float) -> dict:
        new_units = units * (1 + pct) ** e
        return {"elasticity": e, "units": round(new_units, 1), "net_sales": round(new_units * price * (1 + pct), 2),
                "change_in_net_sales": round(new_units * price * (1 + pct) - sales, 2)}

    used = estimated if estimated is not None and estimated < 0 else float(elasticity)
    rows = [scenario(used)] + [scenario(e) for e in (-0.5, -1.0, -1.5) if e != used]
    return {"item": item, "current_units": round(units, 1), "current_avg_price": round(price, 2),
            "current_net_sales": round(sales, 2), "new_price": round(price * (1 + pct), 2),
            "elasticity_used": used, "elasticity_source": "estimated from this item's weekly prices"
            if used == estimated else "assumed", "estimated_elasticity": estimated,
            "scenarios": pd.DataFrame(rows)}


@approved("Run Python you write when no other tool can answer (custom segments, cohorts, retention, regressions, "
          "clustering, simulations...). The code gets two pandas DataFrames, `tx` (one row per payment or refund) and "
          "`items` (one row per item line), with the columns listed under 'Columns for code' in the system prompt; "
          "`pd` and `np` are ready, and math, statistics, itertools, collections, datetime, functools, re, json, "
          "scipy.stats/optimize/cluster and sklearn (linear_model, cluster, preprocessing, metrics, tree, ensemble, "
          "decomposition, model_selection) can be imported. It must assign its answer to `result`: a number, a dict, "
          "or a summary table (results that are the data's own rows or include IDs are refused). No files, network, "
          "names starting with _, eval/query, or to_*/read_* methods besides to_dict/to_frame/to_numpy/to_list/"
          "to_period/to_timestamp/to_datetime/to_numeric. Limit 30 s. print() output comes back too. Filter by date "
          "with the `Day` column (a datetime). Errors come back as text: fix the code and try again.",
          code={"type": "string", "description": "Python source that assigns `result`"},
          purpose={"type": "string", "description": "A short title for what it calculates, shown with the result"})
def run_python(m: Metrics, code, purpose="Custom analysis") -> dict:
    out = sandbox.run(code, m.tx, m.items)
    res = {"purpose": purpose, "result": out["result"]}
    if out["printed"]:
        res["printed"] = out["printed"]
    return res


def _columns(df: pd.DataFrame) -> str:
    kinds = {"datetime64": "datetime", "float": "number", "int": "integer", "object": "text", "str": "text",
             "bool": "true/false", "category": "category"}
    def kind(dtype) -> str:
        return next((v for k, v in kinds.items() if str(dtype).startswith(k)), str(dtype))
    return ", ".join(f"{c} ({kind(d)})" for c, d in df.dtypes.items())


# dataset description (metadata only) ---------------------------------------------------------------------------
def _hours(tx: pd.DataFrame) -> str:
    h = tx["Hour"].dropna()
    return f"{int(h.min())}:00 to {int(h.max())}:59" if not h.empty else "unknown"


def describe(m: Metrics, max_names: int = 150) -> str:
    """What's in the dataset, with no sales figures: counts, coverage, columns and the vocabulary of names."""
    tx, it = m.tx, m.items
    if tx.empty:
        return "The business has no transactions uploaded yet."
    pay = tx["Event Type"].eq("Payment")
    days = pd.DatetimeIndex(tx.loc[pay, "Day"].unique())
    span = pd.date_range(tx["Day"].min(), tx["Day"].max())
    missing = span.difference(days)
    lines = [
        f"- Transactions: {int(pay.sum()):,} payments and {int((~pay).sum()):,} refunds, {tx['Day'].min():%Y-%m-%d} "
        f"to {tx['Day'].max():%Y-%m-%d}; {len(days):,} trading days, {len(missing):,} days in between with no sales "
        f"(closed or not uploaded).",
        f"- Hours with sales: {_hours(tx)}. Dayparts: {', '.join(DAYPARTS)}.",
        "- Per transaction: gross sales, discounts, net sales, tax, tip, refunds and refund reason, tender "
        "(card/cash/other), dining option, location, channel, staff (anonymised IDs).",
    ]
    for label, col in (("Dining options", "Dining Option"), ("Locations", "Location"), ("Channels", "Channel")):
        vals = sorted(v for v in tx[col].dropna().unique() if str(v).strip()) if col in tx else []
        if vals:
            lines.append(f"- {label}: {', '.join(map(str, vals[:20]))}{' …' if len(vals) > 20 else ''}.")
    if "Staff Name" in tx and tx["Staff Name"].str.strip().ne("").any():
        lines.append(f"- Staff on transactions: {tx['Staff Name'].replace('', np.nan).nunique()} people.")
    if it.empty:
        lines.append("- No item-level (line item) export uploaded, so item, category, basket and menu analyses "
                     "won't work.")
    else:
        cats = it.assign(Category=it["Category"].str.strip().replace("", "(none)")).groupby("Category")["Item"] \
            .agg(lambda s: sorted(s.unique()))
        lines.append(f"- Line items: {len(it):,} rows, {it['Day'].min():%Y-%m-%d} to {it['Day'].max():%Y-%m-%d}, "
                     f"{it['Item'].nunique()} items in {len(cats)} categories, each with quantity, gross/net sales, "
                     "discount, tax and price point.")
        lines.append("- Items by category (exact names to use in tool arguments):")
        shown = 0
        for cat, names in cats.items():
            room = max(max_names - shown, 0)
            listed = names[:room]
            shown += len(listed)
            more = f" … and {len(names) - len(listed)} more" if len(names) > len(listed) else ""
            lines.append(f"  - {cat} ({len(names)}): {', '.join(listed)}{more}")
    lines.append(f"- Columns for code (run_python), `tx`: {_columns(tx)}.")
    if not it.empty:
        lines.append(f"- `items`: {_columns(it)}.")
    lines.append("- In `tx`, Event Type is Payment or Refund (refunds have negative Net Sales); Discounts are negative; "
                 "Day is the local date, Hour 0-23, Daypart Morning/Midday/Afternoon/Evening. Items link to tx by "
                 "Transaction ID.")
    return "\n".join(lines)
