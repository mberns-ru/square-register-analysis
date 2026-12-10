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

    run = pl[["Profit"]].cumsum()
    with st.container(key="card_cumulative"):
        T.card_header(t("Profit and loss so far"),
                      "Running profit or loss from your first day of data: net sales less fees"
                      + (" and expenses" if has_exp else "") + ". Green above $0, red below.",
                      pill=t("Running total"))
        s = _with_zero_crossings(run["Profit"])
        up, down = s.where(s >= 0), s.where(s <= 0)  # each side of $0 on its own, meeting exactly at 0
        fig = go.Figure()
        for part, color in ((up, T.GOOD), (down, T.BAD)):
            if part.notna().any():
                fig.add_scatter(x=part.index, y=part, mode="lines", fill="tozeroy", fillcolor=T.rgba(color, .15),
                                line=dict(color=color, width=2.8), hoverinfo="skip", showlegend=False)
        fig.add_scatter(x=run.index, y=run["Profit"], name="Profit / loss", mode="lines",  # hover only
                        line=dict(width=0, color="rgba(0,0,0,0)"), showlegend=False,
                        hovertemplate="%{y:$,.0f}<extra>Profit / loss so far</extra>")
        fig.add_hline(y=0, line=dict(color=T.MUTED, width=1, dash="dot"))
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


def _with_zero_crossings(s: pd.Series) -> pd.Series:
    """The series with a point added at $0 wherever it crosses zero between two days (interpolated in time), so
    the green and red parts meet exactly at the zero line."""
    v, idx = s.to_numpy(dtype=float), s.index
    extra = {}
    for i in range(1, len(v)):
        a, b = v[i - 1], v[i]
        if a * b < 0:
            frac = a / (a - b)
            extra[idx[i - 1] + (idx[i] - idx[i - 1]) * frac] = 0.0
    return pd.concat([s, pd.Series(extra, dtype=float)]).sort_index() if extra else s
