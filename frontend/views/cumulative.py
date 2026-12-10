"""Cumulative page: profit or loss over all the data so far, as a running total. Net sales less processing fees and,
when the expense book has entries, operating expenses (spread over the days they cover, as on the Reports page)."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend import session
from frontend import theme as T
from frontend.i18n import t
from services import reports as svc
from services.ingestion import Ctx
from utils.dates import fmt_date, range_label
from utils.export import to_csv_bytes


def render(ctx: Ctx) -> None:
    if ctx.tx_all.empty:
        T.page_header(t("Cumulative"), "")
        st.info(t("Upload transaction exports to see your running profit."))
        return
    d = ctx.daily_all
    first, last = d.index.min(), d.index.max()
    T.page_header(t("Cumulative"), range_label(first.date(), last.date()))

    book = session.expense_book()
    pl = svc.profit_and_loss(d, first.date(), last.date(), book)
    sales, fees, exp = pl["Net Sales"].sum(), pl["Processing Fees"].sum(), pl["Operating Expenses"].sum()
    profit = pl["Profit"].sum()
    has_exp = exp > 0
    T.tiles([
        T.tile(t("Net sales"), T.money(sales), f"since {fmt_date(first, '%b %-d, %Y')}"),
        T.tile(t("Processing fees"), T.money(fees), f"{fees / sales * 100:.1f}% of net sales" if sales else None),
        T.tile(t("Expenses"), T.money(exp) if has_exp else "–",
               f"{exp / sales * 100:.1f}% of net sales" if has_exp and sales else "none entered yet"),
        T.tile("Profit so far" if profit >= 0 else "Loss so far", T.money(abs(profit)),
               f"{profit / sales * 100:.1f}% margin" if sales else None, profit >= 0),
    ])
    if not has_exp:
        st.caption("No expenses in the expense book yet, so this is net sales less processing fees. Add rent, "
                   "payroll, supplies and other costs on the Expenses page to see true profit or loss.")
        page = st.session_state.get("_pages", {}).get("Expenses")
        if page is not None:
            st.page_link(page, label=t("Expenses"), icon=":material/arrow_forward:")
    st.markdown("")

    run = pl[["Net Sales", "Processing Fees", "Operating Expenses", "Profit"]].cumsum()
    costs = run["Processing Fees"] + run["Operating Expenses"]
    with st.container(key="card_cumulative"):
        T.card_header(t("Profit and loss so far"),
                      "Running totals from your first day of data. The shaded line is profit (or loss) to date: "
                      "net sales less fees" + (" and expenses." if has_exp else "."),
                      pill=t("Running total"))
        good = run["Profit"].iloc[-1] >= 0
        color = T.GOOD if good else T.BAD
        fig = go.Figure()
        fig.add_scatter(x=run.index, y=run["Net Sales"], name="Net sales", mode="lines",
                        line=dict(color=T.INDIGO, width=1.8), hovertemplate="%{y:$,.0f}")
        fig.add_scatter(x=run.index, y=costs, name="Fees and expenses" if has_exp else "Processing fees",
                        mode="lines", line=dict(color=T.MUTED, width=1.8, dash="dash"), hovertemplate="%{y:$,.0f}")
        fig.add_scatter(x=run.index, y=run["Profit"], name="Profit / loss", mode="lines", fill="tozeroy",
                        fillcolor=T.rgba(color, .15), line=dict(color=color, width=2.8),
                        hovertemplate="%{y:$,.0f}")
        fig.add_hline(y=0, line=dict(color=T.LINE, width=1))
        fig.update_yaxes(tickprefix="$")
        fig.update_layout(hovermode="x unified")
        T.chart(fig, 380, key="cum_chart")

    with st.container(key="card_cum_months"):
        T.card_header(t("Month by month"), "Each month's result, and the running total after it")
        m = svc.monthly(pl)
        table = pd.DataFrame({
            "Month": [fmt_date(i, "%b %Y") for i in m.index],
            "Net sales": m["Net Sales"].round(2),
            "Fees": m["Processing Fees"].round(2),
            **({"Expenses": m["Operating Expenses"].round(2)} if has_exp else {}),
            "Profit / loss": m["Profit"].round(2),
            "Running total": m["Profit"].cumsum().round(2),
        }).iloc[::-1]  # newest first
        money = st.column_config.NumberColumn(format="dollar")
        st.dataframe(table, hide_index=True, width="stretch", height=min(38 + 35 * len(table), 420),
                     column_config={c: money for c in table.columns if c != "Month"})
        st.download_button(t("Monthly P&L (CSV)"), to_csv_bytes(table), "cumulative_pl.csv", "text/csv",
                           key="cum_dl", icon=":material/download:")
