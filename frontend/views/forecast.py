from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend import theme as T
from frontend.i18n import t
import config
from services import forecast as svc
from services.ml.base import mark_gaps
from services.ml.registry import FORECASTERS, get_forecaster
from services.ingestion import Ctx
from utils.dates import fmt_date


def render(ctx: Ctx) -> None:
    T.page_header(t("Forecast"), t("Demand forecast for prep and staffing"))
    if not ctx.has_tx:
        st.info(t("Upload transaction exports to forecast."))
        return

    s = ctx.daily_all["Net Sales"]
    origin = s.index.max()
    c1, c2 = st.columns([2.2, 1.5], vertical_alignment="bottom")
    names = list(FORECASTERS)
    model = c1.selectbox(t("Model"), names, index=names.index(config.get_settings().forecast_default), key="fc_model",
                         format_func=lambda n: n.replace("_", " ").capitalize(),
                         help=t("How the forecast is made. The Compare models card below scores each one on your data."))
    horizon = c2.segmented_control(t("Horizon"), [14, 30, 60, 90], default=30, format_func=lambda x: f"{x} days",
                                   key="fc_h") or 30
    with st.spinner("Forecasting…"):
        fc = svc.sales_forecast(ctx.daily_all, horizon, model)
    f, lo, hi, ly, ft, mape = fc.sales, fc.low, fc.high, fc.last_year, fc.transactions, fc.mape

    T.tiles([
        T.tile(f"Forecast net sales, next {horizon} days", T.money(f.sum()),
               f"{T.pct(f.sum(), ly.sum()):+.1f}% vs same days last year" if ly.sum() else None,
               bool(f.sum() >= ly.sum()) if ly.sum() else None),
        T.tile(t("Expected transactions"), f"{ft.sum():,.0f}", f"~{ft.mean():,.0f} per day"),
        T.tile(t("Busiest expected day"), f"{fmt_date(f.idxmax(), '%a %b %-d')}", T.money(f.max())),
        T.tile(t("Backtest error (MAPE)"), f"{mape:.0f}%" if pd.notna(mape) else "–",
               "avg daily miss over the last 4 windows"),
    ])
    st.markdown("")

    with st.container(key="card_fc"):
        T.card_header(t("Daily net sales forecast"),
                      f"From {fmt_date(origin + pd.Timedelta(days=1), '%b %-d, %Y')}. Band shows the typical miss (80%).",
                      pill=model.replace("_", " "))
        hist = mark_gaps(s)[s.index > origin - pd.Timedelta(days=90)]  # months never uploaded show as a gap, not $0
        hist = hist[hist.first_valid_index():]  # don't open on empty space
        fig = go.Figure()
        fig.add_bar(x=hist.index, y=hist, name="Actual daily", marker=dict(color=T.rgba(T.INDIGO, .22)),
                    hovertemplate="%{y:$,.0f}")
        fig.add_scatter(x=hist.index, y=hist.rolling(ctx.window, min_periods=1).mean(),
                        name=f"Actual ({ctx.window}-day avg)", mode="lines",
                        line=dict(color=T.INDIGO, width=2.5, shape="spline", smoothing=0.6), hovertemplate="%{y:$,.0f}")
        fig.add_scatter(x=list(f.index) + list(f.index[::-1]), y=list(hi) + list(lo[::-1]), fill="toself",
                        fillcolor=T.rgba(T.ORANGE, .12), line=dict(width=0), name="Likely range", hoverinfo="skip")
        if ly.notna().any():
            fig.add_scatter(x=f.index, y=ly.values, name="Same days last year", mode="lines",
                            line=dict(color=T.MUTED, width=1.5, dash="dot"), hovertemplate="%{y:$,.0f}")
        fig.add_scatter(x=f.index, y=f, name="Forecast", mode="lines+markers", line=dict(color=T.ORANGE, width=2.5),
                        marker=dict(size=8, color=T.ORANGE, line=dict(color="#fff", width=2)),
                        customdata=list(zip(lo, hi)),
                        hovertemplate="%{y:$,.0f} (likely %{customdata[0]:$,.0f}–%{customdata[1]:$,.0f})")
        # Where history ends and the forecast begins
        fig.add_vline(x=origin + pd.Timedelta(hours=12), line=dict(color=T.LINE, width=1))
        fig.add_annotation(x=origin + pd.Timedelta(hours=12), y=1, yref="paper", text="Forecast →", showarrow=False,
                           xanchor="left", yanchor="top", xshift=6, font=dict(color=T.MUTED, size=12))
        fig.update_yaxes(tickprefix="$", rangemode="tozero")
        fig.update_layout(hovermode="x unified", bargap=0.25)
        T.chart(fig, 400, key="fc_main")

    a, b = st.columns([1.35, 1], gap="medium")
    with a, st.container(key="card_staff"):
        T.card_header(t("Next week: expected transactions"), t("By weekday and daypart, for staffing and prep"))
        grid = svc.staffing_grid(ctx.tx_all, ctx.daily_all["Transactions"], origin)
        fig = go.Figure(go.Heatmap(z=grid.values, x=grid.columns, y=[w[:3] for w in grid.index],
                                   colorscale=[[0, T.TINT], [0.5, T.LAVENDER], [1, T.INDIGO]],
                                   text=grid.round(0).astype(int).values, texttemplate="%{text}",
                                   textfont=dict(size=12), showscale=False, xgap=3, ygap=3,
                                   hovertemplate="%{y} %{x}: ~%{z:.0f} transactions<extra></extra>"))
        fig.update_yaxes(autorange="reversed", showgrid=False, dtick=1, ticks="")
        T.chart(fig, 300, key="fc_heat")
    with b, st.container(key="card_prep"):
        T.card_header(t("Prep list: expected units next 7 days"), f"Top items, {model.replace('_', ' ')} model")
        if ctx.has_items:
            rows = svc.prep_list(ctx.items_all, origin, model)
            mx = max(v for _, v in rows) or 1
            st.markdown(T.progress_bars([(n, v / mx, f"~{v:,.0f}") for n, v in rows],
                                        colors=[T.ORANGE, T.PEACH, T.INDIGO, T.LAVENDER]), unsafe_allow_html=True)
        else:
            st.caption(t("Upload item exports for an item-level prep list."))
    with st.container(key="card_compare"):
        T.card_header(t("Compare models"), t("Each model forecasts the last four stretches of up to 28 days from just before "
                      "each, scored against what actually sold. Lower error is better."), pill="backtest")
        table = _compare(ctx.daily_all, min(horizon, svc.MAX_BACKTEST_HORIZON))
        st.dataframe(table, hide_index=True, width="stretch", column_config={
            "Backtest error %": st.column_config.NumberColumn(format="%.1f%%"),
            "Description": st.column_config.TextColumn(width="large")})
        st.caption("Seasonal naive (same weekday last week) is the baseline: a model that can't beat it isn't adding "
                   "anything. Models that only learn the weekly pattern (Holt-Winters, SARIMA) can't anticipate a "
                   "seasonal change they haven't seen in their window, such as the start of a busy month.")
    st.caption(f"Model: {get_forecaster(model).description} It doesn't know about holidays, events or weather yet.")


@st.cache_data(show_spinner="Comparing models…", max_entries=8)
def _compare(daily_all: pd.DataFrame, horizon: int) -> pd.DataFrame:
    return svc.compare_models(daily_all, horizon)
