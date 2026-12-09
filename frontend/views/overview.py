from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend import session
from frontend import theme as T
from frontend.i18n import t
from services import overview as svc
from services.ingestion import Ctx
from utils.dates import fmt_date


def _delta(now: float, before: float) -> tuple[str | None, bool | None]:
    if not before:
        return None, None
    ch = T.pct(now, before)
    return f"{ch:+.1f}% vs prior period", ch >= 0


def _highlight(label: str, value: str, note: str = "") -> str:
    sub = f'<div class="card-sub" style="margin:0 !important">{T.esc(note)}</div>' if note else ""
    return (f'<div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px;'
            f'padding:9px 0;border-bottom:1px solid {T.LINE}"><div><div style="font-size:.86rem;color:{T.MUTED}">'
            f'{T.esc(label)}</div>{sub}</div><div style="font-weight:600;color:{T.INK};text-align:right">'
            f'{T.esc(value)}</div></div>')


def render(ctx: Ctx) -> None:
    """The essentials at a glance: four numbers, the sales trend, and what stood out. Detail lives on the other
    pages (Items, Seasonality, Forecast, Reports) and in the AI analyst."""
    from frontend.views.login import dashboard_title
    T.page_header(dashboard_title(), ctx.range_label())
    if not ctx.has_tx:
        st.info(t("Upload transaction exports in the sidebar to see the overview."))
        return

    d = ctx.daily
    h = svc.headline(d, ctx.daily_all, ctx.start, ctx.end, session.expense_book())
    net, txns, p_net, p_txns = h.net, h.transactions, h.prior_net, h.prior_transactions
    ticket, p_ticket = (net / txns if txns else 0), (p_net / p_txns if p_txns else 0)
    pc = svc.pace(h)

    if session.can_view_pnl() and h.expenses_total > 0:
        fourth = T.tile(t("Estimated profit"), T.money(h.profit),
                        f"after {T.money(h.expenses_total)} expenses and fees", h.profit >= 0)
    elif pc.vs_last_year:
        fourth = T.tile(t("Pace vs last year"), f"{pc.ratio * 100:.0f}%",
                        f"{'ahead' if pc.ratio >= 1 else 'behind'} by {T.money(abs(net - pc.comparison))}",
                        pc.ratio >= 1)
    else:
        fourth = T.tile(t("Days with sales"), f"{int((d['Net Sales'] > 0).sum())}", f"of {len(d)} days")
    T.tiles([
        T.tile(t("Net sales"), T.money(net), *_delta(net, p_net)),
        T.tile(t("Transactions"), f"{int(txns):,}", *_delta(txns, p_txns)),
        T.tile(t("Average ticket"), T.money(ticket, 2), *_delta(ticket, p_ticket)),
        fourth,
    ])
    st.markdown("")

    with st.container(key="card_trend"):
        T.card_header(t("Net sales trend"), f"{ctx.window}-day average, against the same days last year",
                      pill=f"{ctx.window}-day")
        fig = go.Figure()
        roll = svc.rolling(d["Net Sales"], ctx.window)
        fig.add_bar(x=d.index, y=d["Net Sales"], name="Daily", marker=dict(color=T.rgba(T.INDIGO, .16)),
                    hovertemplate="%{y:$,.0f}")
        fig.add_scatter(x=d.index, y=roll, name=f"{ctx.window}-day average", mode="lines",
                        line=dict(color=T.INDIGO, width=2.8, shape="spline", smoothing=0.8),
                        hovertemplate="%{y:$,.0f}")
        last_year = h.last_year
        if not last_year.empty and last_year["Net Sales"].notna().any():
            ly = svc.last_year_trend(last_year, ctx.window)
            fig.add_scatter(x=ly.index, y=ly.values, name="Same days last year", mode="lines",
                            line=dict(color=T.ORANGE, width=2, dash="dot", shape="spline", smoothing=0.8),
                            hovertemplate="%{y:$,.0f}")
        fig.update_yaxes(tickprefix="$", rangemode="tozero")
        fig.update_layout(hovermode="x unified", bargap=0.2)
        T.chart(fig, 360, key="ov_trend")

    a, b = st.columns([1.15, 1], gap="medium")
    with a, st.container(key="card_highlights"):
        T.card_header(t("Highlights"), t("What stood out in this period"))
        open_days = d["Net Sales"][d["Net Sales"] > 0]
        rows = []
        if not open_days.empty:
            best, worst = open_days.idxmax(), open_days.idxmin()
            rows.append(_highlight(t("Best day"), T.money(open_days.max()), fmt_date(best, "%A, %b %-d")))
            rows.append(_highlight(t("Slowest day"), T.money(open_days.min()), fmt_date(worst, "%A, %b %-d")))
        hr = svc.hourly_sales(ctx.tx)
        if not hr.empty:
            peak = int(hr.idxmax())
            label = f"{peak % 12 or 12}–{(peak + 1) % 12 or 12} {'am' if peak < 12 else 'pm'}"
            rows.append(_highlight(t("Busiest hour"), label, f"{T.money(hr.max())} in the period"))
        tender = svc.tender_mix(ctx.tx)
        if tender:
            tot = sum(v for _, v in tender) or 1
            rows.append(_highlight(t("How customers pay"),
                                   " · ".join(f"{k} {v / tot * 100:.0f}%" for k, v in tender[:2])))
        dining = svc.dining_mix(ctx.tx)
        if dining:
            tot = sum(v for _, v in dining) or 1
            top = sorted([kv for kv in dining if kv[0] != "Not set"], key=lambda kv: -kv[1])[:2]
            rows.append(_highlight(t("Dining"), " · ".join(f"{k} {v / tot * 100:.0f}%" for k, v in top)))
        st.markdown("".join(rows), unsafe_allow_html=True)

    with b, st.container(key="card_cats"):
        T.card_header(t("Top categories"), t("Share of item net sales"))
        if ctx.has_items:
            c = svc.top_categories(ctx.items)
            tot = c.sum()
            rows = [(k, v / c.iloc[0], f"{v / tot * 100:.0f}%") for k, v in c.head(5).items()]
            st.markdown(T.progress_bars(rows), unsafe_allow_html=True)
            items_page = st.session_state.get("_pages", {}).get("Items")
            if items_page is not None:
                st.page_link(items_page, label=t("See every item"), icon=":material/arrow_forward:")
        else:
            st.caption(t("Upload item exports to see categories."))
