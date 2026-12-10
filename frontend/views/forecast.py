from __future__ import annotations

from datetime import timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend import controls
from frontend import theme as T
from frontend.i18n import t
import config
from services import forecast as svc
from services.ml.base import mark_gaps
from services.ml.registry import FORECASTERS, model_label
from services.ingestion import Ctx
from utils.dates import fmt_date


def render(ctx: Ctx) -> None:
    T.page_header(t("Forecast"), t("Demand forecast for prep and staffing"))
    if not ctx.has_tx:
        st.info(t("Upload transaction exports to forecast."))
        return

    s = ctx.daily_all["Net Sales"]
    first, last = s.index.min(), s.index.max()
    c1, c2, c3, c4 = st.columns([1.7, 1.15, 2.0, 0.9], vertical_alignment="bottom")
    names = list(FORECASTERS)
    model = c1.selectbox(t("Model"), names, index=names.index(config.get_settings().forecast_default), key="fc_model",
                         format_func=model_label,
                         help=t("How the forecast is made. The models are described at the bottom of the page."))
    today = controls.today()
    start = c2.date_input(t("Start date"), value=today, key="fc_start", format="MM/DD/YYYY",
                          min_value=(first + pd.Timedelta(days=MIN_HISTORY_DAYS)).date(),
                          max_value=max(today, last.date()) + timedelta(days=2 * 365),
                          help=t("The first day to forecast. Starts today unless you pick another day; a day inside "
                                 "your data is forecast from the sales before it, so you can compare with what sold."))
    start = pd.Timestamp(start or today)
    horizon = c3.segmented_control(t("Horizon"), list(svc.HORIZONS), default=30, key="fc_h",
                                   format_func=lambda x: "1 week" if x == 7 else f"{x} days") or 30
    smoothed = c4.toggle(t("Smoothed"), value=True, key="fc_smooth",
                         help=t("Show a 7-day average of the forecast instead of each day's ups and downs. "
                                "Totals are the same."))
    with st.spinner("Forecasting…"):
        fc = _forecast(ctx.daily_all, horizon, model, start)
        # Forecasting past the data: show the same forecast made `horizon` days before the data ends, next to what
        # sold. From a day inside the data the forecast itself is next to what sold.
        check = _check(ctx.daily_all, horizon, model, fc.train_days) if fc.start > last else None
    f, lo, hi, ly, ft, mape = fc.sales, fc.low, fc.high, fc.last_year, fc.transactions, fc.mape
    origin, start, end = fc.origin, fc.sales.index[0], fc.sales.index[-1]
    _stale_warning(svc.staleness(last, start, end), fc.range_tested)

    period = f"{fmt_date(start, '%b %-d')}–{fmt_date(end, '%b %-d, %Y')}"
    known = fc.actual.notna().sum()
    T.tiles([
        T.tile(f"Forecast net sales, {period}", T.money(f.sum()),
               f"{T.pct(f.sum(), ly.sum()):+.1f}% vs same days last year" if ly.sum() else None,
               bool(f.sum() >= ly.sum()) if ly.sum() else None),
        T.tile(t("Expected transactions"), f"{ft.sum():,.0f}", f"~{ft.mean():,.0f} per day"),
        T.tile(t("Busiest expected day"), f"{fmt_date(f.idxmax(), '%a, %b %-d')}", T.money(f.max())),
        T.tile(t("Last stretch: forecast vs sold"), f"{fc.actual_mape:.0f}%",
               f"average daily miss over the {known} days already sold") if known and pd.notna(fc.actual_mape) else
        T.tile(t("Typical daily miss"), f"{mape:.0f}%",
               f"tested on forecasts made {fc.lead_days}+ days ahead of their data")
        if fc.lead_days > 1 and fc.range_tested and pd.notna(mape) else
        T.tile(t("Last stretch: forecast vs sold"), f"{check.actual_mape:.0f}%",
               f"average daily miss of the forecast made {horizon} days before your data ends")
        if check is not None and pd.notna(check.actual_mape) else
        T.tile(t("Typical daily miss"), f"{mape:.0f}%" if pd.notna(mape) else "–",
               "tested on the last 4 stretches of your data"),
    ])
    st.markdown("")

    with st.container(key="card_fc"):
        T.card_header(t("Daily net sales forecast"),
                      f"From {fmt_date(start, '%b %-d, %Y')}. "
                      + (f"Learns from all your sales, through {fmt_date(origin, '%b %-d, %Y')}. " if origin == last else
                         f"Learns from all your sales before that day (through {fmt_date(origin, '%b %-d, %Y')}), "
                         "so you can compare it with what sold. ")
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
            fig.add_scatter(x=chk_line.index, y=chk_line, name=f"Forecast made on {fmt_date(check.origin, '%b %-d')}",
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
        gap = fc.gap if fc.gap is not None else pd.Series(dtype=float)
        if start > last + pd.Timedelta(days=1):  # days between the latest upload and the forecast: no data yet
            fig.add_vrect(x0=last + pd.Timedelta(hours=12), x1=start - pd.Timedelta(hours=12),
                          fillcolor=T.rgba(T.MUTED, .08), line_width=0)
            fig.add_annotation(x=last + pd.Timedelta(hours=12), y=1, yref="paper", text="No data yet: forecast",
                               showarrow=False, xanchor="left", yanchor="top", xshift=6,
                               font=dict(color=T.MUTED, size=12))
        if not gap.empty:  # the same model's forecast for those days, so the chart doesn't go blank
            gap_line = svc.smooth(pd.concat([gap, f]))[gap.index] if smoothed else gap
            fig.add_scatter(x=list(gap_line.index) + [f.index[0]], y=list(gap_line) + [line.iloc[0]],
                            name="Forecast, no data yet", mode="lines",
                            line=dict(color=T.ORANGE, width=2, dash="dash", shape="spline" if smoothed else "linear"),
                            hovertemplate="%{y:$,.0f}")
        # Where the forecast begins
        fig.add_vline(x=start - pd.Timedelta(hours=12), line=dict(color=T.LINE, width=1))
        fig.add_annotation(x=start - pd.Timedelta(hours=12), y=1, yref="paper", text="Forecast →", showarrow=False,
                           xanchor="left", yanchor="top", xshift=6, font=dict(color=T.MUTED, size=12))
        # Open zoomed on the 30 days before the forecast and the forecast itself (double-click to see it all)
        x0, x1 = start - pd.Timedelta(days=ZOOM_BEFORE_DAYS), end + pd.Timedelta(hours=12)
        shown = [hist, band_hi, gap, ly_line if ly.notna().any() else None, chk_line]
        top = max((float(v[(v.index >= x0) & (v.index <= x1)].max()) for v in shown
                   if v is not None and v.notna().any() and ((v.index >= x0) & (v.index <= x1)).any()), default=0)
        fig.update_xaxes(range=[x0, x1])
        fig.update_yaxes(tickprefix="$", rangemode="tozero", **({"range": [0, top * 1.08]} if top > 0 else {}))
        fig.update_layout(hovermode="x unified", bargap=0.25)
        T.chart(fig, 400, key="fc_main")

    a, b = st.columns([1.35, 1], gap="medium")
    with a, st.container(key="card_staff"):
        T.card_header(t("First week: expected transactions"),
                      f"{t('By weekday and daypart, for staffing and prep')} · {_week(start)}")
        grid = svc.staffing_grid(ctx.tx_all, ctx.daily_all["Transactions"], last, start=start)
        fig = go.Figure(go.Heatmap(z=grid.values, x=grid.columns, y=[w[:3] for w in grid.index],
                                   colorscale=[[0, T.TINT], [0.5, T.LAVENDER], [1, T.INDIGO]],
                                   text=grid.round(0).astype(int).values, texttemplate="%{text}",
                                   textfont=dict(size=12), showscale=False, xgap=3, ygap=3,
                                   hovertemplate="%{y} %{x}: ~%{z:.0f} transactions<extra></extra>"))
        fig.update_yaxes(autorange="reversed", showgrid=False, dtick=1, ticks="")
        T.chart(fig, 300, key="fc_heat")
    with b, st.container(key="card_prep"):
        T.card_header(t("Prep list: expected units, first 7 days"),
                      f"Top items · {model_label(model)} model · {_week(start)}")
        if ctx.has_items:
            rows = _prep(ctx.items_all, min(last, ctx.items_all["Day"].max()), model, start)
            mx = max(v for _, v in rows) or 1
            st.markdown(T.progress_bars([(n, v / mx, f"~{v:,.0f}") for n, v in rows],
                                        colors=[T.ORANGE, T.PEACH, T.INDIGO, T.LAVENDER]), unsafe_allow_html=True)
        else:
            st.caption(t("Upload item exports for an item-level prep list."))
    with st.container(key="card_compare"):
        T.card_header(t("The forecasting models"), t("Listed from most to least accurate on your recent sales"))
        table = _compare(ctx.daily_all, min(horizon, svc.MAX_BACKTEST_HORIZON))
        show = pd.DataFrame({"Model": table["Model"].map(model_label), "How it works": table["Description"]})
        st.dataframe(show, hide_index=True, width="stretch",
                     column_config={"How it works": st.column_config.TextColumn(width="large")})
        st.caption(t("Each model is tested the way it is used: it learns from your first year of sales, forecasts "
                     "the next four weeks, and the test moves forward a month at a time. None of the models know "
                     "about the weather."))


MIN_HISTORY_DAYS = 56  # the earliest start date leaves the models this much history to learn from
ZOOM_BEFORE_DAYS = 30  # the chart opens on this many days before the start date, then the forecast


def _week(start: pd.Timestamp) -> str:
    return f"{fmt_date(start, '%b %-d')}–{fmt_date(start + pd.Timedelta(days=6), '%b %-d')}"


def _stale_warning(st_: svc.Staleness, range_tested: bool) -> None:
    """Say so when the forecast reaches far past the latest data."""
    if st_.level == "ok":
        return
    args = dict(days=st_.reach_days, date=fmt_date(st_.last_data, "%b %-d, %Y"))
    if st_.level == "far":
        msg = t("This forecast reaches {days} days past your latest data ({date}), more than a year. Your sales from "
                "the same days last year aren't in your data either, so treat it as a rough guide and upload your "
                "newer Square exports.").format(**args)
    else:
        msg = t("This forecast reaches {days} days past your latest data ({date}). Forecasts get less reliable the "
                "further they go past your data: upload your newer Square exports for a better one.").format(**args)
    if not range_tested:
        msg += " " + t("The likely range couldn't be tested this far past your data, so it is probably too narrow.")
    (st.error if st_.level == "far" else st.warning)(msg, icon=":material/warning:")


@st.cache_data(show_spinner=False, max_entries=16)
def _forecast(daily_all: pd.DataFrame, horizon: int, model: str, start: pd.Timestamp) -> svc.SalesForecast:
    return svc.sales_forecast(daily_all, horizon, model, start=start)


@st.cache_data(show_spinner=False, max_entries=16)
def _prep(items_all: pd.DataFrame, origin: pd.Timestamp, model: str, start: pd.Timestamp) -> list[tuple[str, float]]:
    return svc.prep_list(items_all, origin, model, start=start)


@st.cache_data(show_spinner=False, max_entries=16)
def _check(daily_all: pd.DataFrame, horizon: int, model: str, train_days: int | None) -> svc.SalesForecast | None:
    return svc.recent_check(daily_all, horizon, model, train_days)


@st.cache_data(show_spinner="Comparing models…", max_entries=8)
def _compare(daily_all: pd.DataFrame, horizon: int) -> pd.DataFrame:
    return svc.compare_models(daily_all, horizon)
