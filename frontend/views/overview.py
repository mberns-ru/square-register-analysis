from __future__ import annotations

import calendar

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend import session
from frontend import theme as T
from frontend.i18n import t
from frontend.views import analyst
from services import overview as svc
from services.ingestion import Ctx
from utils.constants import WEEKDAYS
from utils.dates import fmt_date


def _calendar_html(daily: pd.DataFrame, year: int, month: int) -> str:
    cal = calendar.Calendar(firstweekday=6)  # Sunday first, like the mock
    cm = svc.calendar_month(daily, year, month)
    best, worst, vmax = cm.best, cm.worst, cm.max_value
    rows = []
    for week in cal.monthdayscalendar(year, month):
        cells = []
        for d in week:
            if d == 0:
                cells.append("<td></td>")
                continue
            ts = pd.Timestamp(year, month, d)
            v = svc.day_value(cm, ts)
            cls = "d"
            if best is not None and ts == best:
                cls += " best"
            elif worst is not None and ts == worst:
                cls += " worst"
            elif pd.isna(v) or v <= 0:
                cls += " closed"
            bar = (f'<div class="bar" style="opacity:{0.25 + 0.75 * v / vmax:.2f}"></div>'
                   if pd.notna(v) and v > 0 else "")
            tip = f"{fmt_date(ts, '%a %b %-d')}: ${v:,.0f}" if pd.notna(v) else f"{fmt_date(ts, '%a %b %-d')}: no data"
            cells.append(f'<td title="{tip}"><span class="{cls}">{d}</span>{bar}</td>')
        rows.append("<tr>" + "".join(cells) + "</tr>")
    head = "".join(f"<th>{d}</th>" for d in ["sun", "mon", "tue", "wed", "thu", "fri", "sat"])
    legend = ""
    if best is not None:
        legend = (f'<div class="legend" style="justify-content:center;margin-top:4px">'
                  f'<span><i style="background:{T.ORANGE}"></i>Best ${cm.best_value:,.0f}</span>'
                  + (f'<span><i style="background:{T.INDIGO}"></i>Slowest ${cm.worst_value:,.0f}</span>' if worst is not None else "")
                  + "</div>")
    return f'<table class="cal"><tr>{head}</tr>{"".join(rows)}</table>{legend}'


def render(ctx: Ctx) -> None:
    T.page_header(t("Overview"), ctx.range_label())
    if not ctx.has_tx:
        st.info(t("Upload transaction exports in the sidebar to see the overview."))
        return

    d = ctx.daily
    h = svc.headline(d, ctx.daily_all, ctx.start, ctx.end, session.expense_book())
    prior, last_year, exp = h.prior, h.last_year, h.expenses
    net, txns, p_net, p_txns = h.net, h.transactions, h.prior_net, h.prior_transactions
    exp_total, profit = h.expenses_total, h.profit

    left, mid, right = st.columns([2.15, 1.05, 1.0], gap="medium")

    # ---------------- left column ----------------
    with left:
        a, b = st.columns(2, gap="medium")
        with a, st.container(key="card_kpi", height=330):
            T.card_header(t("Sales summary"), f"vs prior {len(d)} days", pill=f"{len(d)}d")
            st.markdown(
                T.kpi_block(T.money(net), T.pct(net, p_net), "net sales, refunds netted")
                + T.kpi_block(f"{int(txns):,}", T.pct(txns, p_txns), "transactions")
                + (T.kpi_block(T.money(profit), None, f"est. profit after ${exp_total:,.0f} expenses + fees")
                   if exp_total > 0 else
                   T.kpi_block(T.money(net / txns, 2) if txns else "–",
                               T.pct(net / txns if txns else 0, p_net / p_txns if p_txns else 0), "average ticket")),
                unsafe_allow_html=True)
        with b, st.container(key="card_cal", height=330):
            months = pd.period_range(pd.Timestamp(ctx.start), pd.Timestamp(ctx.end), freq="M")
            if "cal_i" not in st.session_state or st.session_state.cal_i >= len(months):
                st.session_state.cal_i = len(months) - 1
            c1, c2, c3 = st.columns([1, 4, 1], vertical_alignment="center")
            if c1.button("‹", key="cal_prev", type="secondary", disabled=st.session_state.cal_i <= 0):
                st.session_state.cal_i -= 1
                st.rerun()
            if c3.button("›", key="cal_next", type="secondary", disabled=st.session_state.cal_i >= len(months) - 1):
                st.session_state.cal_i += 1
                st.rerun()
            pm = months[st.session_state.cal_i]
            c2.markdown(f'<div class="cal-head">{pm.strftime("%B %Y")}</div>', unsafe_allow_html=True)
            st.markdown(_calendar_html(ctx.daily_all, pm.year, pm.month), unsafe_allow_html=True)

        with st.container(key="card_trend"):
            T.card_header(t("Net sales trend"), f"{ctx.window}-day rolling average, against the same days last year",
                          pill=f"{ctx.window}-day")
            fig = go.Figure()
            roll = svc.rolling(d["Net Sales"], ctx.window)
            fig.add_scatter(x=d.index, y=roll, name="This period", mode="lines",
                            line=dict(color=T.INDIGO, width=2.5, shape="spline", smoothing=0.8),
                            fill="tozeroy", fillcolor=T.rgba(T.INDIGO, 0.08), hovertemplate="%{y:$,.0f}")
            if not last_year.empty and last_year["Net Sales"].notna().any():
                ly = svc.last_year_trend(last_year, ctx.window)
                fig.add_scatter(x=ly.index, y=ly.values, name="Same days last year", mode="lines",
                                line=dict(color=T.ORANGE, width=2, shape="spline", smoothing=0.8), hovertemplate="%{y:$,.0f}")
            if exp_total > 0:
                fig.add_scatter(x=exp.index, y=svc.rolling(exp.sum(axis=1), ctx.window),
                                name="Expenses (allocated)", mode="lines",
                                line=dict(color=T.MUTED, width=1.5, dash="dot"), hovertemplate="%{y:$,.0f}")
            fig.add_scatter(x=[roll.index[-1]], y=[roll.iloc[-1]], mode="markers", showlegend=False,
                            marker=dict(size=10, color="#fff", line=dict(color=T.INDIGO, width=2.5)),
                            hovertemplate="%{y:$,.0f}<extra></extra>")
            fig.update_yaxes(tickprefix="$")
            fig.update_layout(hovermode="x unified")
            T.chart(fig, 300, key="ov_trend")

        a, b = st.columns(2, gap="medium")
        with a, st.container(key="card_catmonth"):
            T.card_header(t("Category mix by month"), t("Net sales, last 4 months in range"))
            if ctx.has_items:
                pv, order = svc.category_mix_by_month(ctx.items)
                fig = go.Figure()
                cols = [T.INDIGO, T.LAVENDER, T.ORANGE, T.PEACH, T.NEUTRAL]
                for i, c in enumerate(order):
                    if c in pv:
                        fig.add_bar(y=pv.index.strftime("%b").str.upper(), x=pv[c], name=c, orientation="h",
                                    marker=dict(color=cols[i % 5], cornerradius=4),
                                    hovertemplate=f"{c}: %{{x:$,.0f}}<extra></extra>")
                fig.update_traces(marker_line=dict(color="#fff", width=2))  # a surface gap between segments
                fig.update_layout(barmode="stack", bargap=0.4, legend_traceorder="normal")
                fig.update_xaxes(tickprefix="$", showgrid=True, gridcolor=T.GRID)
                fig.update_yaxes(showgrid=False, autorange="reversed")
                T.chart(fig, 280, key="ov_catm")
            else:
                st.caption(t("Upload item exports to see category mix."))
        with b, st.container(key="card_weekday"):
            T.card_header(t("Sales by weekday"), t("Average per open day, this period vs prior"))
            fig = go.Figure()
            fig.add_bar(x=[w[:3] for w in WEEKDAYS], y=svc.weekday_average(d), name="This period",
                        marker=dict(color=T.ORANGE, cornerradius=3))
            if not prior.empty:
                fig.add_bar(x=[w[:3] for w in WEEKDAYS], y=svc.weekday_average(prior), name="Prior period",
                            marker=dict(color=T.PEACH, cornerradius=3))
            fig.update_layout(barmode="group", bargap=0.3, bargroupgap=0.12)
            fig.update_yaxes(tickprefix="$")
            T.chart(fig, 280, key="ov_wd")

    # ---------------- middle column ----------------
    with mid:
        with st.container(key="card_cats"):
            T.card_header(t("Top categories"), t("Share of item net sales"))
            if ctx.has_items:
                c = svc.top_categories(ctx.items)
                tot = c.sum()
                rows = [(k, v / c.iloc[0], f"{v / tot * 100:.0f}%") for k, v in c.head(4).items()]
                st.markdown(T.progress_bars(rows), unsafe_allow_html=True)
            else:
                st.caption(t("Upload item exports."))

        with st.container(key="card_gauge"):
            pc = svc.pace(h)
            ratio, ly_net = pc.ratio, pc.comparison if pc.vs_last_year else 0
            if pc.vs_last_year:
                title, sub = "Pace vs last year", f"Net sales as a share of the same days in {h.last_year_start.year}"
                caption = (f"{T.money(net)} this period against {T.money(ly_net)} last year — "
                           f"{'ahead' if ratio >= 1 else 'behind'} by {T.money(abs(net - ly_net))}.")
            else:
                title, sub = "Pace vs prior period", "Net sales as a share of the prior period"
                caption = f"{T.money(net)} this period against {T.money(p_net)} in the prior period."
            T.card_header(title, sub)
            shown = min(ratio, 1.0)
            fig = go.Figure(go.Pie(values=[shown, 1 - shown], hole=0.82, sort=False, direction="clockwise",
                                   marker=dict(colors=[T.INDIGO, T.LAVENDER_SOFT]), textinfo="none",
                                   hoverinfo="skip"))
            fig.add_annotation(text=f"{ratio * 100:.1f}%" if abs(ratio - 1) < 0.01 else f"{ratio * 100:.0f}%", showarrow=False, font=dict(size=30, color=T.INK))
            fig.update_layout(showlegend=False, margin=dict(l=20, r=20, t=6, b=6))
            T.chart(fig, 210, key="ov_gauge")
            st.markdown(f'<p class="card-sub" style="text-align:center">{T.esc(caption)}</p>', unsafe_allow_html=True)
            if st.button(t("Ask why"), width="stretch", key="ov_askwhy"):
                ly_end = pd.Timestamp(ctx.end) - pd.DateOffset(years=1)
                analyst.ask_from_anywhere(f"Why were net sales {'up' if ratio >= 1 else 'down'} "
                                          f"in {ctx.end:%B %Y} vs {ly_end:%B %Y}?" if ly_net > 0 else
                                          f"Why was {ctx.end:%B %Y} different from the month before?")

        with st.container(key="card_hours"):
            T.card_header(t("Busiest hours"), t("Net sales by hour of day"))
            hr = svc.hourly_sales(ctx.tx)
            fig = go.Figure()
            peak = hr.max()
            fig.add_bar(x=[f"{int(h) % 12 or 12}{'a' if h < 12 else 'p'}" for h in hr.index], y=hr.values,
                        marker=dict(color=[T.ORANGE if v == peak else T.LAVENDER for v in hr.values]),
                        text=[T.money(v) if v == peak else "" for v in hr.values], textposition="outside",
                        textfont=dict(color=T.INK, size=12), cliponaxis=False,
                        hovertemplate="%{x}: %{y:$,.0f}<extra></extra>")
            fig.update_yaxes(tickprefix="$", showgrid=True, range=[0, peak * 1.18])
            fig.update_layout(bargap=0.3)
            T.chart(fig, 240, key="ov_hours")

    # ---------------- right column ----------------
    with right:
        with st.container(key="card_search"):
            def _ask():
                if st.session_state.ov_q.strip():
                    # callbacks run before the script, so the analyst panel at the top picks this up
                    st.session_state.pending_q = st.session_state.ov_q.strip()
                    st.session_state.analyst_open = True
                st.session_state.ov_q = ""
            st.text_input(t("Ask"), placeholder="🔍  Ask the analyst… e.g. why was August slow?",
                          label_visibility="collapsed", key="ov_q", on_change=_ask)

        with st.container(key="card_yoy"):
            T.card_header(t("Monthly net sales"), t("This year and last year"))
            y1 = pd.Timestamp(ctx.end).year
            by_year = svc.monthly_by_year(ctx.daily_all, [y1, y1 - 1])
            fig = go.Figure()
            for y, col, width in [(y1, T.INDIGO, 2.5), (y1 - 1, T.ORANGE, 2)]:
                s = by_year[y]
                s = s[s > 0]  # a month with no sales at all is a month that wasn't uploaded
                if s.empty:
                    continue
                fig.add_scatter(x=[calendar.month_abbr[m] for m in s.index.month], y=s.values, name=str(y),
                                mode="lines+markers", marker=dict(size=7, line=dict(color="#fff", width=1.5)),
                                line=dict(color=col, width=width, shape="spline"),
                                hovertemplate="%{y:$,.0f}")
            T.all_months(fig)
            fig.update_yaxes(tickprefix="$", rangemode="tozero")
            fig.update_layout(hovermode="x unified")
            T.chart(fig, 250, key="ov_yoy")

        with st.container(key="card_dining"):
            T.card_header(t("Dining option"), t("Share of payments"))
            st.markdown(T.segmented(svc.dining_mix(ctx.tx)), unsafe_allow_html=True)

        with st.container(key="card_tender"):
            T.card_header(t("Payment method"), t("Share of amount collected"))
            vals = svc.tender_mix(ctx.tx)
            tot = sum(v for _, v in vals) or 1
            fig = go.Figure(go.Pie(labels=[k for k, _ in vals], values=[v for _, v in vals], hole=0.62, sort=False,
                                   marker=dict(colors=[T.ORANGE, T.INDIGO, T.LAVENDER], line=dict(color="#fff", width=3)),
                                   textinfo="none", hovertemplate="%{label}: %{value:$,.0f} (%{percent})<extra></extra>"))
            if vals:
                fig.add_annotation(text=f"<b>{vals[0][1] / tot * 100:.0f}%</b><br><span style='font-size:11px;color:{T.MUTED}'>{vals[0][0]}</span>",
                                   showarrow=False, font=dict(size=20, color=T.INK))
            fig.update_layout(legend=dict(orientation="h", yanchor="top", y=-0.02, xanchor="center", x=0.5),
                              margin=dict(l=10, r=10, t=4, b=4))
            T.chart(fig, 250, key="ov_tender")
