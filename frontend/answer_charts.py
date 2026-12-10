"""A chart for an AI Analyst answer, drawn from the table behind it (shared by the Analyst page and pinned answers).

Rules a reader would expect: the label column across, the main figure up (net sales, amounts, units, average
ticket; never a "Change" column); months and days as a line; long names (items) as horizontal bars; two periods
being compared side by side; an unusual day against its normal level.
"""

from __future__ import annotations

import re

import pandas as pd
import plotly.graph_objects as go

from frontend import theme as T
from utils.constants import MONEY_METRICS
from utils.formatting import heading

PREFERRED = ("net_sales", "net sales", "amount", "units", "avg_ticket", "transactions", "count", "tips", "refunds")
MONEY_WORDS = {"amount", "baseline", "price", "sales", "ticket", "tips", "refunds", "discounts", "change"}
TIME_COLS = {"month", "day", "date", "week"}
PERIOD = re.compile(r"^(?:[A-Z][a-z]{2,8} \d{4}|Q[1-4] \d{4}|\d{4})$")  # "August 2026", "Q2 2026", "2025"


def _key(c) -> str:
    return str(c).strip().lower().replace(" ", "_")


def _is_money(col) -> bool:
    k = _key(col)
    return k in MONEY_METRICS or any(w in k for w in MONEY_WORDS) or bool(PERIOD.match(str(col)))


def _value_column(df: pd.DataFrame, numeric: list) -> object | None:
    ranked = sorted(numeric, key=lambda c: next((i for i, p in enumerate(PREFERRED) if _key(c) == _key(p)),
                                                len(PREFERRED)))
    usable = [c for c in ranked if "change" not in _key(c) and _key(c) != "baseline"]
    return usable[0] if usable else None


def bars_figure(bars: list[tuple[str, float]]) -> go.Figure:
    """Percent changes (e.g. by daypart), up in the primary color, down in the accent."""
    fig = go.Figure(go.Bar(x=[k for k, _ in bars], y=[v for _, v in bars],
                           marker=dict(color=[T.INDIGO if v >= 0 else T.ORANGE for _, v in bars], cornerradius=5),
                           text=[f"{v:+.1f}%" for _, v in bars], textposition="outside",
                           hovertemplate="%{x}: %{y:+.1f}%<extra></extra>"))
    ymax = max(abs(v) for _, v in bars) * 1.3 or 1
    fig.update_yaxes(ticksuffix="%", zeroline=True, zerolinecolor=T.LINE, range=[-ymax, ymax])
    return fig


def figure_for(tables: list[tuple[str, pd.DataFrame]]) -> go.Figure | None:
    """A chart for the first table that has a label column and a figure to plot; None when nothing fits."""
    for _, df in tables:
        if df is None or len(df) < 2:
            continue
        numeric = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
        labels = [c for c in df.columns if c not in numeric]
        if not numeric or not labels:
            continue
        x = df[labels[0]].astype(str)
        periods = [c for c in numeric if PERIOD.match(str(c))]
        fig = go.Figure()
        money = False
        if len(periods) >= 2:  # a comparison: the two periods side by side
            for col, color in zip(periods[:2], (T.INDIGO, T.PEACH)):
                fig.add_bar(x=x, y=df[col], name=str(col), marker=dict(color=color, cornerradius=4),
                            hovertemplate="%{x}: %{y:$,.0f}<extra>" + str(col) + "</extra>")
            fig.update_layout(barmode="group", bargap=0.3)
            money = True
        else:
            y = _value_column(df, numeric)
            if y is None:
                continue
            money = _is_money(y)
            fmt = "%{y:$,.0f}" if money else "%{y:,.0f}"
            name = heading(y)
            over_time = _key(labels[0]) in TIME_COLS
            if over_time and len(df) >= 3 and _key(labels[0]) != "day":  # a trend over months/weeks: a line
                fig.add_scatter(x=x, y=df[y], mode="lines+markers", name=name,
                                line=dict(color=T.INDIGO, width=2.5, shape="spline", smoothing=0.6),
                                marker=dict(size=7, color=T.INDIGO, line=dict(color="#fff", width=1.5)),
                                hovertemplate="%{x}: " + fmt + "<extra></extra>")
            elif not over_time and (x.str.len().max() > 12 or len(df) > 8):  # long names: horizontal bars
                fmt_x = fmt.replace("%{y", "%{x")
                fig.add_bar(y=x, x=df[y], orientation="h", name=name, marker=dict(color=T.INDIGO, cornerradius=4),
                            hovertemplate="%{y}: " + fmt_x + "<extra></extra>")
                fig.update_yaxes(autorange="reversed")
                if money:
                    fig.update_xaxes(tickprefix="$")
            else:
                fig.add_bar(x=x, y=df[y], name=name, marker=dict(color=T.INDIGO, cornerradius=4),
                            hovertemplate="%{x}: " + fmt + "<extra></extra>")
            base = next((c for c in numeric if _key(c) == "baseline"), None)
            if base is not None:  # unusual days against their normal level
                fig.add_scatter(x=x, y=df[base], mode="markers+lines", name="Normal level",
                                line=dict(color=T.ORANGE, dash="dot", width=1.5), marker=dict(size=6, color=T.ORANGE),
                                hovertemplate="%{x}: " + fmt + "<extra>normal</extra>")
        if money and not fig.layout.xaxis.tickprefix:
            fig.update_yaxes(tickprefix="$")
        fig.update_yaxes(rangemode="tozero")
        fig.update_layout(showlegend=len(fig.data) > 1)
        return fig
    return None


def chart_height(tables: list[tuple[str, pd.DataFrame]]) -> int:
    """Taller for long lists drawn as horizontal bars."""
    n = max((len(df) for _, df in tables if df is not None), default=0)
    return 240 if n <= 8 else min(240 + 18 * (n - 8), 420)
