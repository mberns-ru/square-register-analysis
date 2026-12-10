from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend import theme as T
from frontend.i18n import t
import config
from services import forecast as svc
from services.ml.base import mark_gaps
from services.ml.registry import FORECASTERS, get_forecaster, model_label
from services.ingestion import Ctx
from utils.dates import fmt_date


def render(ctx: Ctx) -> None:
    T.page_header(t("Forecast"), t("Demand forecast for prep and staffing"))
    if not ctx.has_tx:
        st.info(t("Upload transaction exports to forecast."))
        return

    s = ctx.daily_all["Net Sales"]
    last = s.index.max()
    c1, c2, c3 = st.columns([2.2, 1.5, 0.9], vertical_alignment="bottom")
    names = list(FORECASTERS)
    model = c1.selectbox(t("Model"), names, index=names.index(config.get_settings().forecast_default), key="fc_model",
                         format_func=model_label,
                         help=t("How the forecast is made. The Compare models card below scores each one on your data."))
    horizon = c2.segmented_control(t("Horizon"), [14, 30, 60, 90], default=30, format_func=lambda x: f"{x} days",
                                   key="fc_h") or 30
    smoothed = c3.toggle(t("Smoothed"), value=True, key="fc_smooth",
                         help=t("Show a 7-day average of the forecast instead of each day's ups and downs. "
                                "Totals are the same."))
    with st.spinner("Forecasting…"):
        fc = _forecast(ctx.daily_all, horizon, model)
        check = _check(ctx.daily_all, horizon, model, fc.train_days)
    f, lo, hi, ly, ft, mape = fc.sales, fc.low, fc.high, fc.last_year, fc.transactions, fc.mape
    origin = fc.origin

    T.tiles([
        T.tile(f"Forecast net sales, next {horizon} days", T.money(f.sum()),
               f"{T.pct(f.sum(), ly.sum()):+.1f}% vs same days last year" if ly.sum() else None,
               bool(f.sum() >= ly.sum()) if ly.sum() else None),
        T.tile(t("Expected transactions"), f"{ft.sum():,.0f}", f"~{ft.mean():,.0f} per day"),
        T.tile(t("Busiest expected day"), f"{fmt_date(f.idxmax(), '%a, %b %-d')}", T.money(f.max())),
        T.tile(t("Last stretch: forecast vs sold"), f"{check.actual_mape:.0f}%",
               f"average daily miss of the forecast made {horizon} days ago") if check is not None and pd.notna(check.actual_mape) else
        T.tile(t("Typical daily miss"), f"{mape:.0f}%" if pd.notna(mape) else "–",
               "tested on the last 4 stretches of your data"),
    ])
    st.markdown("")

    with st.container(key="card_fc"):
        T.card_header(t("Daily net sales forecast"),
                      f"From {fmt_date(origin + pd.Timedelta(days=1), '%b %-d, %Y')}. Learns from "
                      f"{_window_label(fc.train_days)}, the amount that forecast best recently. "
                      + ("The line is a 7-day average; the shaded band is where 8 in 10 weeks land." if smoothed else
                         "The shaded band is where 8 in 10 days land."),
                      pill=model_label(model))
        hist = mark_gaps(s)[s.index > origin - pd.Timedelta(days=max(90, horizon + 14))]  # months never uploaded show as a gap, not $0
        hist = hist[hist.first_valid_index():]  # don't open on empty space
        fig = go.Figure()
        fig.add_bar(x=hist.index, y=hist, name="Actual daily", marker=dict(color=T.rgba(T.INDIGO, .22)),
                    hovertemplate="%{y:$,.0f}")
        fig.add_scatter(x=hist.index, y=hist.rolling(ctx.window, min_periods=1).mean(),
                        name=f"Actual ({ctx.window}-day avg)", mode="lines",
                        line=dict(color=T.INDIGO, width=2.5, shape="spline", smoothing=0.6), hovertemplate="%{y:$,.0f}")
        if smoothed:  # a 7-day average: the level and turns, not each day's swing
            line, band_lo, band_hi = fc.smooth_sales, fc.smooth_low, fc.smooth_high
            ly_line = svc.smooth(ly) if ly.notna().any() else ly
            chk_line = svc.smooth(check.sales) if check is not None else None
        else:
            line, band_lo, band_hi, ly_line = f, lo, hi, ly
            chk_line = check.sales if check is not None else None
        fig.add_scatter(x=list(f.index) + list(f.index[::-1]), y=list(band_hi) + list(band_lo[::-1]), fill="toself",
                        fillcolor=T.rgba(T.ORANGE, .12), line=dict(width=0), name="Likely range", hoverinfo="skip")
        if chk_line is not None:
            fig.add_scatter(x=chk_line.index, y=chk_line, name=f"Forecast made {horizon} days ago",
                            mode="lines", line=dict(color=T.ORANGE, width=1.8, dash="dash", shape="spline"),
                            hovertemplate="%{y:$,.0f}")
        if ly.notna().any():
            fig.add_scatter(x=f.index, y=ly_line.values, name="Same days last year", mode="lines",
                            line=dict(color=T.MUTED, width=1.5, dash="dot", shape="spline" if smoothed else "linear"),
                            hovertemplate="%{y:$,.0f}")
        if smoothed:
            fig.add_scatter(x=f.index, y=f, name="Forecast, each day", mode="markers",
                            marker=dict(size=5, color=T.rgba(T.ORANGE, .45)), hovertemplate="%{y:$,.0f}")
            fig.add_scatter(x=f.index, y=line, name="Forecast (7-day average)", mode="lines",
                            line=dict(color=T.ORANGE, width=3, shape="spline", smoothing=0.8),
                            customdata=list(zip(band_lo, band_hi)),
                            hovertemplate="%{y:$,.0f} a day (likely %{customdata[0]:$,.0f}–%{customdata[1]:$,.0f})")
        else:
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
        grid = svc.staffing_grid(ctx.tx_all, ctx.daily_all["Transactions"], last)
        fig = go.Figure(go.Heatmap(z=grid.values, x=grid.columns, y=[w[:3] for w in grid.index],
                                   colorscale=[[0, T.TINT], [0.5, T.LAVENDER], [1, T.INDIGO]],
                                   text=grid.round(0).astype(int).values, texttemplate="%{text}",
                                   textfont=dict(size=12), showscale=False, xgap=3, ygap=3,
                                   hovertemplate="%{y} %{x}: ~%{z:.0f} transactions<extra></extra>"))
        fig.update_yaxes(autorange="reversed", showgrid=False, dtick=1, ticks="")
        T.chart(fig, 300, key="fc_heat")
    with b, st.container(key="card_prep"):
        T.card_header(t("Prep list: expected units next 7 days"), f"Top items · {model_label(model)} model")
        if ctx.has_items:
            rows = svc.prep_list(ctx.items_all, last, model)
            mx = max(v for _, v in rows) or 1
            st.markdown(T.progress_bars([(n, v / mx, f"~{v:,.0f}") for n, v in rows],
                                        colors=[T.ORANGE, T.PEACH, T.INDIGO, T.LAVENDER]), unsafe_allow_html=True)
        else:
            st.caption(t("Upload item exports for an item-level prep list."))
    with st.container(key="card_compare"):
        T.card_header(t("Compare models"), t("Each model forecasts the last four stretches of up to 28 days from just before "
                      "each, scored against what actually sold. Lower is better."), pill=t("Tested on your data"))
        table = _compare(ctx.daily_all, min(horizon, svc.MAX_BACKTEST_HORIZON)).copy()
        table["Model"] = table["Model"].map(model_label)
        table = table.rename(columns={"Backtest error %": "Typical daily miss"})
        st.dataframe(table, hide_index=True, width="stretch", column_config={
            "Typical daily miss": st.column_config.NumberColumn(format="%.1f%%"),
            "Description": st.column_config.TextColumn(width="large")})
        st.caption("Seasonal naive (same weekday last week) is the baseline: a model that can't beat it isn't adding "
                   "anything. Models that only learn the weekly pattern (Holt-Winters, SARIMA) can't anticipate a "
                   "seasonal change they haven't seen in their window, such as the start of a busy month.")
    knows = model in ("calendar_aware", "ensemble")
    st.caption(f"Model: {get_forecaster(model).description}" +
               ("" if knows else " It doesn't know about terms, holidays or events; Calendar aware does.") +
               " None of the models know about weather yet.")


def _window_label(days: int | None) -> str:
    return {None: "all history", 730: "the last 2 years", 365: "the last year", 182: "the last 6 months"}.get(
        days, f"the last {days} days")


@st.cache_data(show_spinner=False, max_entries=16)
def _forecast(daily_all: pd.DataFrame, horizon: int, model: str) -> svc.SalesForecast:
    return svc.sales_forecast(daily_all, horizon, model)


@st.cache_data(show_spinner=False, max_entries=16)
def _check(daily_all: pd.DataFrame, horizon: int, model: str, train_days: int | None) -> svc.SalesForecast | None:
    return svc.recent_check(daily_all, horizon, model, train_days)


@st.cache_data(show_spinner="Comparing models…", max_entries=8)
def _compare(daily_all: pd.DataFrame, horizon: int) -> pd.DataFrame:
    return svc.compare_models(daily_all, horizon)
