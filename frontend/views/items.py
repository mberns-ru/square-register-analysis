from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from frontend import controls
from frontend import theme as T
from frontend.i18n import t
from services import items as svc
from services.ingestion import Ctx


def render(ctx: Ctx) -> None:
    T.page_header(t("Item performance"), ctx.range_label())
    if ctx.has_tx or ctx.has_items:
        _days = (ctx.tx_all if ctx.has_tx else ctx.items_all)["Day"]
        controls.period_bar(_days.min().date(), _days.max().date(), rolling=True)
    if not ctx.has_items:
        st.info(t("Upload item exports in the sidebar to see item performance."))
        return

    cats = sorted(svc.with_category_labels(ctx.items)["Category"].unique())
    cost = st.session_state.cat_cost = svc.cost_table(cats, st.session_state.get("cat_cost"))
    tbl = svc.item_table(ctx.items, cost)

    T.tiles([
        T.tile(t("Units sold"), f"{tbl['Units'].sum():,.0f}"),
        T.tile(t("Item net sales"), T.money(tbl["Net"].sum())),
        T.tile(t("Est. item margin"), T.money(tbl["Est. margin"].sum()),
               f"{tbl['Est. margin'].sum() / tbl['Net'].sum() * 100:.0f}% of item sales" if tbl["Net"].sum() else None, True),
        T.tile(t("Distinct items"), f"{len(tbl):,}"),
        T.tile(t("Flagged items"), f"{int(tbl['Flag'].sum())}", "sell well, earn little", False),
    ])
    st.markdown("")

    left, right = st.columns([1.45, 1], gap="medium")
    with left, st.container(key="card_topitems"):
        c1, c2 = st.columns([3, 2], vertical_alignment="center")
        with c1:
            T.card_header(t("Top items"), t("Ranked over the selected period"))
        by = c2.segmented_control(t("Rank by"), ["Net", "Units", "Est. margin"], default="Net",
                                  label_visibility="collapsed", key="it_by") or "Net"
        top_n = 15
        ti = tbl.sort_values(by, ascending=False).head(top_n).iloc[::-1]
        fig = go.Figure()
        fig.add_bar(y=ti["Item"], x=ti[by], orientation="h",
                    marker=dict(color=[T.ORANGE if f else T.INDIGO for f in ti["Flag"]], cornerradius=4),
                    customdata=ti[["Units", "Net", "Est. margin"]].values,
                    hovertemplate="%{y}<br>Units %{customdata[0]:,.0f} · Net %{customdata[1]:$,.0f} · "
                                  "Margin %{customdata[2]:$,.0f}<extra></extra>")
        fig.update_layout(bargap=0.3)
        if by != "Units":
            fig.update_xaxes(tickprefix="$")
        T.chart(fig, 470, key="it_top")
        st.markdown(f'<div class="legend"><span><i style="background:{T.INDIGO}"></i>Item</span>'
                    f'<span><i style="background:{T.ORANGE}"></i>Flagged: high volume, low margin per unit</span></div>',
                    unsafe_allow_html=True)

    with right:
        with st.container(key="card_catdonut"):
            T.card_header(t("Category share"), t("Item net sales"))
            big = svc.category_share(tbl)
            fig = go.Figure(go.Pie(labels=big.index, values=big.values, hole=0.6, sort=False,
                                   marker=dict(colors=T.SERIES, line=dict(color="#fff", width=3)),
                                   textinfo="none", hovertemplate="%{label}: %{value:$,.0f} (%{percent})<extra></extra>"))
            fig.add_annotation(text=f"<b>{big.iloc[0] / big.sum() * 100:.0f}%</b><br>"
                                    f"<span style='font-size:11px;color:{T.MUTED}'>{T.esc(big.index[0])}</span>",
                               showarrow=False, font=dict(size=20))
            fig.update_layout(legend=dict(orientation="v", y=0.5, x=1.02, xanchor="left", yanchor="middle"),
                              margin=dict(l=0, r=0, t=4, b=4))
            T.chart(fig, 240, key="it_cat")
        with st.container(key="card_flags"):
            T.card_header(t("Sells well, earns little"), t("Top-quartile volume, bottom-quartile margin per unit"))
            fl = svc.flagged(tbl)
            if fl.empty:
                st.caption(t("No items flagged with the current cost assumptions."))
            else:
                st.markdown(T.progress_bars(
                    [(r["Item"], r["Units"] / fl["Units"].max(),
                      f"{r['Units']:,.0f} units · ${r['Margin / unit']:.2f}/unit") for _, r in fl.iterrows()],
                    colors=[T.ORANGE, T.PEACH]), unsafe_allow_html=True)

    with st.container(key="card_itemtrend"):
        c1, c2 = st.columns([2, 3], vertical_alignment="center")
        with c1:
            T.card_header(t("Item trend"), f"Daily units, {ctx.window}-day rolling average")
        default = list(tbl.sort_values("Net", ascending=False)["Item"].head(3))
        pick = c2.multiselect(t("Items"), sorted(tbl["Item"]), default=default, label_visibility="collapsed",
                              key="it_pick")
        if pick:
            tr = svc.item_trend(ctx.items, pick, ctx.start, ctx.end, ctx.window)
            fig = go.Figure()
            for i, c in enumerate(tr.columns):
                fig.add_scatter(x=tr.index, y=tr[c], name=c, mode="lines",
                                line=dict(color=T.SERIES[i % len(T.SERIES)], width=2, shape="spline"),
                                hovertemplate="%{y:,.1f} units")
            fig.update_layout(hovermode="x unified")
            T.chart(fig, 300, key="it_trend")

    with st.container(key="card_itemtable"):
        T.card_header(t("Every item"), t("Units, sales and estimated margin. Margin uses the cost % per category below."))
        t1, t2 = st.tabs(["Items", "Cost assumptions"])
        with t1:
            show = tbl.sort_values("Net", ascending=False)[
                ["Category", "Item", "Units", "Avg price", "Net", "Discounts", "Est. margin", "Margin / unit", "Flag"]]
            st.dataframe(show, width="stretch", hide_index=True, height=380, column_config={
                "Units": st.column_config.NumberColumn(format="%d"),
                "Avg price": st.column_config.NumberColumn(format="$%.2f"),
                "Net": st.column_config.NumberColumn("Net sales", format="$%.0f"),
                "Discounts": st.column_config.NumberColumn(format="$%.0f"),
                "Est. margin": st.column_config.NumberColumn(format="$%.0f"),
                "Margin / unit": st.column_config.NumberColumn(format="$%.2f"),
                "Flag": st.column_config.CheckboxColumn("Low margin"),
            })
        with t2:
            st.caption(t("Ingredient and packaging cost as a share of each category's net sales. Square exports don't "
                       "include costs, so these are estimates until ingredient costing is added."))
            edited = st.data_editor(cost, hide_index=True, width="stretch", key="cost_editor",
                                    disabled=["Category"],
                                    column_config={"Cost %": st.column_config.NumberColumn(min_value=0, max_value=100,
                                                                                           step=1, format="%.0f%%")})
            if not edited.equals(cost):
                st.session_state.cat_cost = edited
                st.rerun()
