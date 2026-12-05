from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend import session
from frontend import theme as T
from frontend.i18n import t
from services import reports as svc
from services.ingestion import Ctx, LoadReport
from utils.export import to_csv_bytes


def _quality(rep: LoadReport | None, label: str) -> None:
    if rep is None:
        st.caption(f"No {label} loaded.")
        return
    st.dataframe(pd.DataFrame(svc.quality_rows(rep), columns=[label.capitalize(), "Count"]), hide_index=True, width="stretch")
    if rep.unreadable:
        st.warning("Couldn't read: " + ", ".join(rep.unreadable))


def render(ctx: Ctx) -> None:
    T.page_header(t("Reports"), ctx.range_label())
    if not ctx.has_tx:
        st.info(t("Upload transaction exports to build reports."))
        return
    book = session.expense_book()
    pl = svc.profit_and_loss(ctx.daily, ctx.start, ctx.end, book)
    m = svc.monthly(pl)
    rev, fees, exp, prof = pl["Net Sales"].sum(), pl["Processing Fees"].sum(), pl["Operating Expenses"].sum(), pl["Profit"].sum()
    T.tiles([
        T.tile(t("Net sales"), T.money(rev)),
        T.tile(t("Processing fees"), T.money(fees), f"{fees / rev * 100:.1f}% of sales" if rev else None),
        T.tile(t("Operating expenses"), T.money(exp), "add them on the Expenses page" if exp == 0 else None,
               None if exp else False),
        T.tile(t("Estimated profit"), T.money(prof), f"{prof / rev * 100:.1f}% margin" if rev else None, prof >= 0),
    ])
    st.markdown("")

    with st.container(key="card_plchart"):
        T.card_header(t("Monthly profit & loss"), t("Net sales, costs and estimated profit"))
        fig = go.Figure()
        xl = m.index.strftime("%b %Y")
        fig.add_bar(x=xl, y=m["Net Sales"], name="Net sales", marker=dict(color=T.INDIGO, cornerradius=4))
        fig.add_bar(x=xl, y=m["Operating Expenses"] + m["Processing Fees"], name="Expenses + fees",
                    marker=dict(color=T.PEACH, cornerradius=4))
        fig.add_scatter(x=xl, y=m["Profit"], name="Profit", mode="lines+markers",
                        line=dict(color=T.ORANGE, width=2.4),
                        marker=dict(size=7, color="#fff", line=dict(color=T.ORANGE, width=2)))
        fig.update_layout(barmode="group", bargap=0.3, bargroupgap=0.1)
        fig.update_yaxes(tickprefix="$")
        fig.add_hline(y=0, line=dict(color=T.LINE, width=1))
        T.chart(fig, 320, key="rp_pl")

    a, b = st.columns([1.6, 1], gap="medium")
    with a, st.container(key="card_pltable"):
        T.card_header(t("Monthly P&L table"))
        show = m.copy()
        show.index = show.index.strftime("%Y-%m")
        st.dataframe(show, width="stretch", column_config={
            c: st.column_config.NumberColumn(format="dollar") for c in show.columns if c != "Margin %"
        } | {"Margin %": st.column_config.NumberColumn(format="%.1f%%")})
    with b, st.container(key="card_downloads"):
        T.card_header(t("Downloads"), t("Exports for your accountant or your records"))
        st.download_button(t("Monthly P&L (CSV)"), to_csv_bytes(show, index=True), "monthly_pl.csv", "text/csv",
                           width="stretch")
        d = svc.daily_summary(ctx.daily, ctx.window)
        st.download_button(t("Daily summary (CSV)"), to_csv_bytes(d, index=True), "daily_summary.csv", "text/csv",
                           width="stretch")
        months = pd.period_range(pd.Timestamp(ctx.start), pd.Timestamp(ctx.end), freq="M")[::-1]
        mo = st.selectbox(t("Monthly report"), months, format_func=lambda p: p.strftime("%B %Y"), key="rp_month")
        report = svc.month_report_html(ctx.tx_all, ctx.items_all if ctx.has_items else pd.DataFrame(), mo,
                                       svc.full_month_pl(ctx.daily_all, book), T.palette())
        st.download_button(f"{mo.strftime('%B %Y')} report (printable HTML)", report.encode(),
                           f"report-{mo}.html", "text/html", width="stretch")

    with st.container(key="card_quality"):
        T.card_header(t("Data quality"), t("Rejected rows are surfaced here, not silently dropped"))
        q1, q2 = st.columns(2)
        with q1:
            _quality(ctx.tx_report, "transactions")
        with q2:
            _quality(ctx.items_report, "items")

