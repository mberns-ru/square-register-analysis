from __future__ import annotations

import calendar

import plotly.graph_objects as go
import streamlit as st

from frontend import controls
from frontend import theme as T
from frontend.i18n import t
from services import seasonality as svc
from services.ingestion import Ctx
from utils.constants import DAYPART_HOURS, DAYPARTS, WEEKDAYS


def render(ctx: Ctx) -> None:
    T.page_header(t("Seasonality"), t("Patterns by month, weekday and hour"))
    if ctx.has_tx or ctx.has_items:
        _days = (ctx.tx_all if ctx.has_tx else ctx.items_all)["Day"]
        controls.period_bar(_days.min().date(), _days.max().date(), rolling=False)
    if not ctx.has_tx:
        st.info(t("Upload transaction exports to see seasonality."))
        return

    sm = svc.summary(ctx.daily_all, ctx.daily, ctx.tx)
    midx, peak, low = sm.month_index, sm.peak_month, sm.low_month

    T.tiles([
        T.tile(t("Strongest month"), calendar.month_name[peak], f"{(midx[peak] - 1) * 100:+.0f}% vs a typical month", True),
        T.tile(t("Softest month"), calendar.month_name[low], f"{(midx[low] - 1) * 100:+.0f}% vs a typical month", False),
        T.tile(t("Best weekday"), sm.best_weekday or "–",
               T.money(sm.best_weekday_avg) + " on average" if sm.best_weekday else None),
        T.tile(t("Biggest daypart"), sm.top_daypart,
               f"{sm.top_daypart_share * 100:.0f}% of sales · {DAYPART_HOURS[sm.top_daypart]}"),
    ])
    st.markdown("")

    a, b = st.columns([1.4, 1], gap="medium")
    with a, st.container(key="card_years"):
        T.card_header(t("Year over year"), t("Monthly net sales for each year in the data"))
        mon = svc.monthly_sales(ctx.daily_all)
        fig = go.Figure()
        years = sorted(mon.index.year.unique())
        cols = [T.PEACH, T.LAVENDER, T.ORANGE, T.INDIGO]
        for i, y in enumerate(years):
            m = mon[(mon.index.year == y) & (mon > 0)]  # a month with no sales at all wasn't uploaded
            if m.empty:
                continue
            c = cols[(i - len(years)) % len(cols)]
            fig.add_scatter(x=m.index.strftime("%b"), y=m.values, name=str(y), mode="lines+markers",
                            line=dict(color=c, width=2.5 if y == years[-1] else 1.8, shape="spline"),
                            marker=dict(size=8 if y == years[-1] else 6, line=dict(color="#fff", width=1.5)),
                            hovertemplate="%{y:$,.0f}")
        T.all_months(fig)
        fig.update_yaxes(tickprefix="$", rangemode="tozero")
        fig.update_layout(hovermode="x unified")
        T.chart(fig, 340, key="se_years")
    with b, st.container(key="card_midx"):
        T.card_header(t("Seasonal index"), t("Each month vs the yearly average (100 = typical)"))
        fig = go.Figure(go.Bar(x=[calendar.month_abbr[m] for m in midx.index], y=midx.values * 100,
                               marker=dict(color=[T.ORANGE if v >= 1 else T.INDIGO for v in midx.values],
                                           cornerradius=4),
                               hovertemplate="%{x}: %{y:.0f}<extra></extra>"))
        fig.add_hline(y=100, line=dict(color=T.MUTED, width=1), annotation_text="typical", annotation_position="top left",
                      annotation_font=dict(color=T.MUTED, size=11))
        fig.update_yaxes(range=[max(0, midx.min() * 100 - 15), midx.max() * 100 + 8])
        T.chart(fig, 340, key="se_idx")

    a, b = st.columns([1.4, 1], gap="medium")
    with a, st.container(key="card_heat"):
        T.card_header(t("When customers come in"), t("Average net sales per week, by weekday and hour (selected period)"))
        g = svc.weekday_hour(ctx.tx, ctx.start, ctx.end)
        fig = go.Figure(go.Heatmap(z=g.values, x=[f"{int(h) % 12 or 12}{'a' if h < 12 else 'p'}" for h in g.columns],
                                   y=[w[:3] for w in WEEKDAYS],
                                   colorscale=[[0, T.TINT], [0.5, T.LAVENDER], [1, T.INDIGO]],
                                   showscale=False, xgap=3, ygap=3,
                                   hovertemplate="%{y} %{x}: %{z:$,.0f}/week<extra></extra>"))
        fig.update_yaxes(autorange="reversed", showgrid=False, dtick=1, ticks="")
        T.chart(fig, 300, key="se_heat")
    with b, st.container(key="card_daypart"):
        T.card_header(t("Daypart mix by month"), t("Share of net sales"))
        g = svc.daypart_mix_by_month(ctx.tx_all, ctx.end)
        fig = go.Figure()
        for c, col in zip(DAYPARTS, [T.PEACH, T.ORANGE, T.INDIGO, T.LAVENDER]):
            fig.add_bar(x=g.index.strftime("%b %y"), y=g[c], name=c, marker=dict(color=col, line=dict(color="#fff", width=2)),
                        hovertemplate=f"{c} %{{x}}: %{{y:.0f}}%<extra></extra>")
        fig.update_layout(barmode="stack", bargap=0.35)
        fig.update_yaxes(ticksuffix="%", range=[0, 100])
        T.chart(fig, 300, key="se_dp")
