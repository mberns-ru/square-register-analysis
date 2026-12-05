from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from frontend import theme as T
from frontend.i18n import t
from services import refunds as svc
from services.ingestion import Ctx


def render(ctx: Ctx) -> None:
    T.page_header(t("Refunds"), ctx.range_label())
    if not ctx.has_tx:
        st.info(t("Upload transaction exports to see refunds."))
        return

    sm = svc.summary(ctx.tx, ctx.tx_all, ctx.start, ctx.end)
    ref, linked = sm.refunds, sm.linked
    amt, p_amt, gross, match_rate, partial = sm.amount, sm.prior_amount, sm.payments_net, sm.match_rate, sm.partial_refunds

    T.tiles([
        T.tile(t("Refunded"), T.money(amt, 2), f"{T.pct(amt, p_amt):+.0f}% vs prior" if p_amt else None,
               (amt <= p_amt) if p_amt else None),
        T.tile(t("Refunds"), f"{sm.count:,}", f"{sm.prior_count:,} in prior period"),
        T.tile(t("Refund rate"), f"{amt / gross * 100:.2f}%" if gross else "–", "of net sales"),
        T.tile(t("Same-day refunds"), f"{sm.same_day_share * 100:.0f}%" if sm.same_day_share is not None else "–",
               "likely ring-up mistakes"),
        T.tile(t("Matched to payment"), f"{match_rate * 100:.0f}%", f"{partial} partial refunds"),
    ])
    st.markdown("")
    if ref.empty:
        with st.container(key="card_norefunds"):
            T.card_header(t("No refunds in this period"), t("Try a longer period from the sidebar."))
        return

    a, b = st.columns([1.5, 1], gap="medium")
    with a, st.container(key="card_refmonth"):
        T.card_header(t("Refunds over time"), t("Monthly amount refunded and count"))
        m = svc.monthly(ctx.tx_all, ctx.start, ctx.end)
        fig = go.Figure()
        lbl = m.index.strftime("%b %Y")
        fig.add_bar(x=lbl, y=m["Amount"], name="Amount", marker=dict(color=T.INDIGO, cornerradius=4),
                    hovertemplate="%{x}: %{y:$,.2f}<extra></extra>")
        fig.add_scatter(x=lbl, y=m["Count"], name="Count", yaxis="y2", mode="lines+markers",
                        line=dict(color=T.ORANGE, width=2.2),
                        marker=dict(size=7, color="#fff", line=dict(color=T.ORANGE, width=2)))
        fig.update_layout(yaxis=dict(tickprefix="$"),
                          yaxis2=dict(overlaying="y", side="right", showgrid=False, rangemode="tozero", tickformat="d",
                                      tickfont=dict(color=T.MUTED, size=10)))
        T.chart(fig, 300, key="ref_m")

    with b, st.container(key="card_refreason"):
        T.card_header(t("Why refunds happen"), t("By reason, amount refunded"))
        r = svc.by_reason(ref)
        top = r.head(6)
        st.markdown(T.progress_bars([(k, v["Amount"] / top["Amount"].max(), f"{T.money(v['Amount'], 0)} · {int(v['Count'])}")
                                     for k, v in top.iterrows()]), unsafe_allow_html=True)

    a, b = st.columns([1, 1.5], gap="medium")
    with a, st.container(key="card_refwhen"):
        T.card_header(t("When refunds happen"), t("Count by daypart, selected period"))
        dp = svc.by_daypart(ref)
        fig = go.Figure(go.Bar(x=dp.index, y=dp.values, marker=dict(color=[T.INDIGO, T.LAVENDER, T.ORANGE, T.PEACH],
                                                                       cornerradius=5),
                               hovertemplate="%{x}: %{y} refunds<extra></extra>"))
        fig.update_yaxes(tickformat="d")
        T.chart(fig, 260, key="ref_when")
    with b, st.container(key="card_reftable"):
        T.card_header(t("Refund log"), t("Each refund linked to its original payment"))
        show = svc.refund_log(linked)
        st.dataframe(show, hide_index=True, width="stretch", height=260, column_config={
            "Day": st.column_config.DateColumn("Refunded"), "Paid on": st.column_config.DateColumn(),
            "Amount": st.column_config.NumberColumn(format="$%.2f"),
            "Original": st.column_config.NumberColumn(format="$%.2f")})
