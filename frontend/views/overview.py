from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import config
from frontend import controls
from frontend import session
from frontend import theme as T
from frontend.i18n import t
from services import forecast as fsvc
from services import overview as svc
from services.ml.base import mark_gaps
from services.ml.registry import model_label
from services.ingestion import Ctx
from utils.dates import filter_range, fmt_date, range_label


def _delta(now: float, before: float, vs: str = "prior period") -> tuple[str | None, bool | None]:
    if not before:
        return None, None
    ch = T.pct(now, before)
    return f"{ch:+.1f}% vs {vs}", ch >= 0


def _highlight(label: str, value: str, note: str = "") -> str:
    sub = f'<div class="card-sub" style="margin:0 !important">{T.esc(note)}</div>' if note else ""
    return (f'<div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px;'
            f'padding:9px 0;border-bottom:1px solid {T.LINE}"><div><div style="font-size:.86rem;color:{T.MUTED}">'
            f'{T.esc(label)}</div>{sub}</div><div style="font-weight:600;color:{T.INK};text-align:right">'
            f'{T.esc(value)}</div></div>')


WEEK, AROUND = "week", "around"  # the Dashboard's two views


def render(ctx: Ctx) -> None:
    """The essentials at a glance: four numbers, the sales trend, and what stood out. Detail lives on the other
    pages (Items, Seasonality, Forecast, Reports) and in the AI analyst.

    Two views: the week at a glance (this week, Monday to Sunday, the rest of it forecast) and the 45 days before
    today next to the 45 days from today (forecast). Before today only real, uploaded sales are shown and counted:
    days after the latest upload stay empty ("no sales uploaded"), never estimated. Forecasts start today."""
    from frontend.views.login import dashboard_title
    today = pd.Timestamp(ctx.end)
    week_start = today - pd.Timedelta(days=today.weekday())
    if ctx.tx_all.empty:
        T.page_header(dashboard_title(), ctx.range_label())
        st.info(t("Upload transaction exports in the sidebar to see the overview."))
        return

    labels = {WEEK: t("Week at a glance"), AROUND: t("Last 45 days and next 45 days")}
    view = st.session_state.get("dash_view") or WEEK
    if view == WEEK:  # totals: Monday through today; chart: the whole week
        start, chart_start, chart_end = week_start, week_start, week_start + pd.Timedelta(days=6)
    else:
        start, chart_start = pd.Timestamp(ctx.start), pd.Timestamp(ctx.start)
        chart_end = today + pd.Timedelta(days=controls.DASHBOARD_FUTURE_DAYS - 1)
    T.page_header(dashboard_title(), range_label(chart_start.date(), chart_end.date()))
    st.segmented_control(t("View"), list(labels), format_func=labels.get, key="dash_view", default=WEEK,
                         help="Week at a glance: this week, Monday to Sunday. The other view: the 45 days before "
                              "today and the 45 days from today. Days from today on are forecast.")

    # Days after the latest upload are filled in with a forecast, through the end of the chart
    last = ctx.daily_all.index.max()
    model = config.get_settings().forecast_default
    daily_all = _real_before(_extend(ctx.daily_all, max(chart_end, today), model), today)
    d = _days(daily_all, start, today)  # the totals: through today, real sales only (a forecast today isn't counted)
    is_fc = d["Forecast"].astype(bool)
    d = d.copy()
    d.loc[is_fc.to_numpy(), [col for col in d.columns if col != "Forecast"]] = np.nan
    no_data = d["Net Sales"].isna()
    h = svc.headline(d, daily_all, start.date(), today.date(), session.expense_book())
    net, txns, p_net, p_txns = h.net, h.transactions, h.prior_net, h.prior_transactions
    vs = "prior period"
    if view == WEEK:  # this week so far against the same days last week, not the days just before Monday
        lw = _days(daily_all, start - pd.Timedelta(days=7), today - pd.Timedelta(days=7))
        p_net, p_txns, vs = lw["Net Sales"].sum(), lw["Transactions"].sum(), "same days last week"
    ticket, p_ticket = (net / txns if txns else 0), (p_net / p_txns if p_txns else 0)
    pc = svc.pace(h)
    c = _days(daily_all, chart_start, chart_end)  # the chart
    ahead = c[c.index > today]

    if view == WEEK and not ahead.empty:
        fourth = T.tile(t("Rest of the week"), T.money(ahead["Net Sales"].sum()),
                        f"forecast, {fmt_date(ahead.index[0], '%a')}–{fmt_date(ahead.index[-1], '%a')}")
    elif session.can_view_pnl() and h.expenses_total > 0:
        fourth = T.tile(t("Estimated profit"), T.money(h.profit),
                        f"after {T.money(h.expenses_total)} expenses and fees", h.profit >= 0)
    elif pc.vs_last_year:
        fourth = T.tile(t("Pace vs last year"), f"{pc.ratio * 100:.0f}%",
                        f"{'ahead' if pc.ratio >= 1 else 'behind'} by {T.money(abs(net - pc.comparison))}",
                        pc.ratio >= 1)
    else:
        fourth = T.tile(t("Days with sales"), f"{int((d['Net Sales'] > 0).sum())}", f"of {len(d)} days")
    if no_data.all():  # nothing uploaded for these days: say so rather than show $0
        T.tiles([T.tile(t("Net sales"), "–", "no sales uploaded yet"), T.tile(t("Transactions"), "–"),
                 T.tile(t("Average ticket"), "–"), fourth])
    else:
        T.tiles([
            T.tile(t("Net sales"), T.money(net), *_delta(net, p_net, vs)),
            T.tile(t("Transactions"), f"{int(txns):,}", *_delta(txns, p_txns, vs)),
            T.tile(t("Average ticket"), T.money(ticket, 2), *_delta(ticket, p_ticket, vs)),
            fourth,
        ])
    note = f"Totals cover the sales uploaded for {range_label(start.date(), today.date())}."
    missing = int(no_data.sum())
    if missing:
        note += (f" {missing} of those days have no uploaded sales yet (your latest data is from "
                 f"{fmt_date(last, '%b %-d, %Y')}), so they're left out, not estimated. Upload newer Square exports "
                 "on the Data page to fill them in.")
    if (c.index >= today).any():
        note += f" From today on, the chart shows a forecast ({model_label(model)})."
    st.caption(note)
    st.markdown("")

    with st.container(key="card_trend"):
        if view == WEEK:
            T.card_header(t("This week, day by day"),
                          "Gray: days already past. Orange: today and the rest of the week, forecast.",
                          pill=f"{fmt_date(chart_start, '%b %-d')}–{fmt_date(chart_end, '%b %-d')}")
            fig = _week_chart(c, ctx.daily_all, today)
            T.chart(fig, 360, key="ov_week")
        else:
            T.card_header(t("Net sales trend"),
                          f"Gray: the {controls.DASHBOARD_PAST_DAYS} days before today. Orange: today and the next "
                          f"{controls.DASHBOARD_FUTURE_DAYS - 1} days, forecast. Lines are {ctx.window}-day averages.",
                          pill=f"{ctx.window}-day")
            fig = _around_chart(c, daily_all, ctx.daily_all, today, ctx.window)
            T.chart(fig, 360, key="ov_trend")

    tx, items = filter_range(ctx.tx_all, start.date(), today.date()), filter_range(ctx.items_all, start.date(),
                                                                                   today.date())
    a, b = st.columns([1.15, 1], gap="medium")
    with a, st.container(key="card_highlights"):
        T.card_header(t("Highlights"), t("What stood out in this period"))
        open_days = d["Net Sales"][(d["Net Sales"] > 0) & ~is_fc]  # days that really sold, not forecast
        rows = []
        if not open_days.empty:
            best, worst = open_days.idxmax(), open_days.idxmin()
            rows.append(_highlight(t("Best day"), T.money(open_days.max()), fmt_date(best, "%A, %b %-d")))
            rows.append(_highlight(t("Slowest day"), T.money(open_days.min()), fmt_date(worst, "%A, %b %-d")))
        hr = svc.hourly_sales(tx)
        if not hr.empty:
            peak = int(hr.idxmax())
            label = f"{peak % 12 or 12}–{(peak + 1) % 12 or 12} {'am' if peak < 12 else 'pm'}"
            rows.append(_highlight(t("Busiest hour"), label, f"{T.money(hr.max())} in the period"))
        tender = svc.tender_mix(tx)
        if tender:
            tot = sum(v for _, v in tender) or 1
            rows.append(_highlight(t("How customers pay"),
                                   " · ".join(f"{k} {v / tot * 100:.0f}%" for k, v in tender[:2])))
        dining = svc.dining_mix(tx)
        if dining:
            tot = sum(v for _, v in dining) or 1
            top = sorted([kv for kv in dining if kv[0] != "Not set"], key=lambda kv: -kv[1])[:2]
            rows.append(_highlight(t("Dining"), " · ".join(f"{k} {v / tot * 100:.0f}%" for k, v in top)))
        if rows:
            st.markdown("".join(rows), unsafe_allow_html=True)
        else:
            st.caption(t("No uploaded sales in this period yet. Upload newer Square exports on the Data page."))

    with b, st.container(key="card_cats"):
        T.card_header(t("Top categories"), t("Share of item net sales"))
        if not items.empty:
            c = svc.top_categories(items)
            tot = c.sum()
            rows = [(k, v / c.iloc[0], f"{v / tot * 100:.0f}%") for k, v in c.head(5).items()]
            st.markdown(T.progress_bars(rows), unsafe_allow_html=True)
            items_page = st.session_state.get("_pages", {}).get("Items")
            if items_page is not None:
                st.page_link(items_page, label=t("See every item"), icon=":material/arrow_forward:")
        elif not ctx.items_all.empty:
            st.caption(t("No uploaded item sales in this period yet."))
        else:
            st.caption(t("Upload item exports to see categories."))


def _days(daily_all: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    """Every day from start to end. A day with no row in the data had no sales (0, not forecast); a day left empty
    by _real_before (no sales uploaded yet) stays empty."""
    rng = pd.date_range(start, end)
    out = daily_all.reindex(rng)
    absent = ~rng.isin(daily_all.index)
    out.loc[absent] = out.loc[absent].fillna(0)
    out["Forecast"] = out["Forecast"].fillna(False).astype(bool)
    return out


def _mark_today(fig: go.Figure, today: pd.Timestamp) -> None:
    """A vertical line through today, labelled with the date at the top of the plot (under the legend)."""
    fig.add_vline(x=today, layer="below", line=dict(color=T.INK, width=1.5, dash="dash"))
    fig.add_annotation(x=today, y=1, yref="paper", yanchor="top", showarrow=False, yshift=-2,
                       text=f"<b>Today</b> · {fmt_date(today, '%a, %b %-d')}", font=dict(color=T.INK, size=12),
                       bgcolor=T.CARD, bordercolor=T.INK, borderwidth=1, borderpad=3)


def _real_before(daily_all: pd.DataFrame, today: pd.Timestamp) -> pd.DataFrame:
    """Days before today keep only what really sold: those after the latest upload (filled with a forecast by
    _extend) are emptied, so nothing in the past is an estimate. Forecasts stay from today on."""
    out = daily_all.copy()
    gap = (out.index < today) & out["Forecast"].astype(bool).to_numpy()
    cols = [col for col in out.columns if col != "Forecast"]
    out.loc[gap, cols] = np.nan
    return out


def _no_data_marks(fig: go.Figure, c: pd.DataFrame, mask: np.ndarray) -> None:
    """Small marks on past days with no uploaded sales (instead of estimated bars)."""
    if mask.any():
        fig.add_scatter(x=c.index[mask], y=np.zeros(int(mask.sum())), name="No sales uploaded", mode="markers",
                        marker=dict(symbol="x-thin", size=9, line=dict(color=T.MUTED, width=1.6)),
                        hovertemplate="No sales uploaded<extra></extra>")


def _segments(c: pd.DataFrame, today: pd.Timestamp) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Masks over the chart's days: past with sales data, past without any (no sales uploaded), today and after
    (forecast)."""
    past = c.index < today
    missing = c["Net Sales"].isna().to_numpy()
    return past & ~missing, past & missing, ~past


def _week_chart(c: pd.DataFrame, daily_actual: pd.DataFrame, today: pd.Timestamp) -> go.Figure:
    """One bar per day of the week, each labelled with its net sales; the same weekday last year as a marker."""
    sold, est, fut = _segments(c, today)
    fig = go.Figure()
    _no_data_marks(fig, c, est)
    for mask, name, color in ((sold, "Sold", T.rgba(T.MUTED, .45)),
                              (fut, "Forecast", T.rgba(T.ORANGE, .55))):
        if mask.any():
            y = c["Net Sales"][mask]
            fig.add_bar(x=c.index[mask], y=y, name=name, marker=dict(color=color),
                        text=[T.money(v) for v in y], textposition="outside", cliponaxis=False,
                        hovertemplate="%{y:$,.0f}")
    ly_idx = c.index - pd.Timedelta(days=364)  # same weekday, a year earlier
    ly = mark_gaps(daily_actual["Net Sales"]).reindex(ly_idx)
    if ly.notna().any():
        fig.add_scatter(x=c.index, y=ly.values, name="Same weekday last year", mode="markers",
                        marker=dict(symbol="line-ew", size=26, line=dict(color=T.INDIGO, width=2.5)),
                        hovertemplate="%{y:$,.0f}")
    _mark_today(fig, today)
    fig.update_xaxes(tickformat="%a<br>%b %-d", dtick=86400000, showgrid=False)
    top = max(float(np.nan_to_num(c["Net Sales"].max())), float(ly.max()) if ly.notna().any() else 0.0)
    fig.update_yaxes(tickprefix="$", range=[0, top * 1.35 or 1])  # room for the bar labels and Today
    fig.update_layout(hovermode="x unified", bargap=0.3, barmode="overlay")
    return fig


def _around_chart(c: pd.DataFrame, daily_all: pd.DataFrame, daily_actual: pd.DataFrame, today: pd.Timestamp,
                  window: int) -> go.Figure:
    """Daily bars and the rolling average: gray before today, orange from today; last year dotted."""
    sold, est, fut = _segments(c, today)
    roll = svc.rolling(daily_all["Net Sales"], window).reindex(c.index)
    roll[c["Net Sales"].isna().to_numpy()] = np.nan  # no average drawn across days with no uploaded sales
    fig = go.Figure()

    def line(mask, name, color, dash=None, join_before=False):
        """The rolling average over `mask`, joined to the day before it so the line doesn't break."""
        idx = np.flatnonzero(mask)
        if not len(idx):
            return
        if join_before and idx[0] > 0:
            idx = np.r_[idx[0] - 1, idx]
        r = roll.iloc[idx]
        fig.add_scatter(x=r.index, y=r, name=name, mode="lines", hovertemplate="%{y:$,.0f}",
                        line=dict(color=color, width=2.8, dash=dash, shape="spline", smoothing=0.8))

    _no_data_marks(fig, c, est)
    for mask, name, color in ((sold, "Daily", T.rgba(T.MUTED, .30)),
                              (fut, "Daily, forecast", T.rgba(T.ORANGE, .24))):
        if mask.any():
            fig.add_bar(x=c.index[mask], y=c["Net Sales"][mask], name=name, hovertemplate="%{y:$,.0f}",
                        marker=dict(color=color))
    line(sold, f"{window}-day average", T.MUTED)
    line(fut, f"{window}-day average, forecast", T.ORANGE, join_before=True)
    ly_all = mark_gaps(daily_actual["Net Sales"])
    ly_s, ly_e = c.index[0] - pd.DateOffset(years=1), c.index[-1] - pd.DateOffset(years=1)
    ly_frame = ly_all[(ly_all.index >= ly_s) & (ly_all.index <= ly_e)].to_frame("Net Sales")
    if ly_frame["Net Sales"].notna().any():
        ly = svc.last_year_trend(ly_frame, window)
        fig.add_scatter(x=ly.index, y=ly.values, name="Same days last year", mode="lines",
                        line=dict(color=T.INDIGO, width=1.8, dash="dot", shape="spline", smoothing=0.8),
                        hovertemplate="%{y:$,.0f}")
    _mark_today(fig, today)
    fig.update_yaxes(tickprefix="$", range=[0, float(np.nan_to_num(c["Net Sales"].max())) * 1.18 or 1])  # room for Today
    fig.update_layout(hovermode="x unified", bargap=0.2, barmode="overlay")
    return fig


@st.cache_data(show_spinner="Forecasting up to today…", max_entries=8)
def _extend(daily_all: pd.DataFrame, end: pd.Timestamp, model: str) -> pd.DataFrame:
    return fsvc.extend_through(daily_all, end, model)
