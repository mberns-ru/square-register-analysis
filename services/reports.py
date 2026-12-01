"""Reports page data: profit & loss, CSV-ready summaries, the printable monthly report and data quality."""

from __future__ import annotations

from datetime import date

import pandas as pd

from services.expenses import daily_allocation
from services.ingestion import LoadReport
from utils.formatting import esc
from utils.money import format_money as money
from utils.money import pct_change as pct

def profit_and_loss(daily: pd.DataFrame, start: date, end: date, expense_book: pd.DataFrame) -> pd.DataFrame:
    """Daily P&L: Net Sales, Refunds, Tips, Processing Fees, Operating Expenses (allocated) and Profit."""
    exp = daily_allocation(expense_book, start, end)
    tot = exp.sum(axis=1) if not exp.empty and exp.shape[1] else pd.Series(0.0, index=daily.index)
    pl = pd.DataFrame({
        "Net Sales": daily["Net Sales"],
        "Refunds": daily["Refunds"],
        "Tips": daily["Tips"],
        "Processing Fees": daily["Processing Fees"],
        "Operating Expenses": tot.reindex(daily.index, fill_value=0),
    })
    pl["Profit"] = pl["Net Sales"] - pl["Processing Fees"] - pl["Operating Expenses"]
    return pl


def monthly(pl: pd.DataFrame) -> pd.DataFrame:
    """Daily P&L summed by month, plus Margin % (profit / net sales)."""
    m = pl.resample("MS").sum()
    m["Margin %"] = (m["Profit"] / m["Net Sales"].where(m["Net Sales"] != 0) * 100).astype(float)
    return m


def full_month_pl(daily_all: pd.DataFrame, expense_book: pd.DataFrame) -> pd.DataFrame:
    """Monthly Net Sales, Fees, Exp(enses) and Profit over all data (for the monthly report)."""
    d = daily_all
    exp = daily_allocation(expense_book, d.index.min().date(), d.index.max().date())
    tot = exp.sum(axis=1) if not exp.empty and exp.shape[1] else pd.Series(0.0, index=d.index)
    p = pd.DataFrame({"Net Sales": d["Net Sales"], "Fees": d["Processing Fees"], "Exp": tot})
    p["Profit"] = p["Net Sales"] - p["Fees"] - p["Exp"]
    return p.resample("MS").sum()


def daily_summary(daily: pd.DataFrame, window: int) -> pd.DataFrame:
    d = daily.copy()
    d[f"Rolling Net Sales ({window}d)"] = d["Net Sales"].rolling(window, min_periods=1).mean()
    return d


def quality_rows(rep: LoadReport) -> list[tuple[str, int]]:
    return [("Files", rep.files), ("Rows read", rep.rows_read), ("Rows kept", rep.rows_kept),
            ("Unreadable files", len(rep.unreadable)), ("Rows with bad dates (rejected)", rep.bad_dates),
            ("Duplicate rows dropped", rep.duplicates), ("Voided (excluded)", rep.voided), *rep.extra.items()]


REPORT_COLOR_KEYS = ("GOOD", "BAD", "MUTED", "CANVAS", "INK", "GRID")


def month_report_html(tx_all: pd.DataFrame, items: pd.DataFrame, month: pd.Period, pl_m: pd.DataFrame,
                      colors: dict) -> str:
    """A standalone, printable HTML sales report for one month.

    pl_m comes from full_month_pl; `items` are the item rows to rank (empty -> no top-items rows); `colors` must
    hold REPORT_COLOR_KEYS (the app passes its current theme palette)."""
    c = {k: colors[k] for k in REPORT_COLOR_KEYS}
    s, e = month.start_time, month.end_time.normalize()
    prev = (month - 1)
    row = pl_m.loc[month.start_time] if month.start_time in pl_m.index else None
    tx = tx_all[(tx_all["Day"] >= s) & (tx_all["Day"] <= e)]
    ptx = tx_all[(tx_all["Day"] >= prev.start_time) & (tx_all["Day"] <= prev.end_time.normalize())]
    pay, ppay = tx[tx["Event Type"] == "Payment"], ptx[ptx["Event Type"] == "Payment"]
    net, pnet = tx["Net Sales"].sum(), ptx["Net Sales"].sum()
    it = items[(items["Day"] >= s) & (items["Day"] <= e)] if not items.empty else pd.DataFrame()
    top = it.groupby("Item").agg(Units=("Qty", "sum"), Net=("Net Sales", "sum")).nlargest(10, "Net") \
        if not it.empty else pd.DataFrame()

    def kpi(lbl, v, d=None):
        dd = f'<div style="font-size:12px;color:{c["GOOD"] if (d or 0) >= 0 else c["BAD"]}">{d:+.1f}% vs {prev.strftime("%b")}</div>' \
            if d is not None else ""
        return (f'<div style="flex:1;background:#fff;border-radius:16px;padding:14px 18px">'
                f'<div style="font-size:12px;color:{c["MUTED"]}">{lbl}</div>'
                f'<div style="font-size:24px;font-weight:600">{v}</div>{dd}</div>')

    kpis = "".join([
        kpi("Net sales", money(net), pct(net, pnet)),
        kpi("Transactions", f"{len(pay):,}", pct(len(pay), len(ppay))),
        kpi("Average ticket", money(pay["Net Sales"].mean() if len(pay) else 0, 2)),
        kpi("Est. profit", money(row["Profit"]) if row is not None else "–"),
    ])
    rows = "".join(f"<tr><td>{esc(i)}</td><td style='text-align:right'>{r['Units']:,.0f}</td>"
                   f"<td style='text-align:right'>{money(r['Net'])}</td></tr>" for i, r in top.iterrows())
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{month.strftime("%B %Y")} sales report</title>
<style>body{{font-family:Poppins,system-ui,sans-serif;background:{c["CANVAS"]};color:{c["INK"]};padding:32px;max-width:900px;margin:auto}}
h1{{font-weight:600}} table{{width:100%;border-collapse:collapse;background:#fff;border-radius:16px;overflow:hidden}}
td,th{{padding:8px 14px;border-bottom:1px solid {c["GRID"]};font-size:14px;text-align:left}} th{{color:{c["MUTED"]};font-weight:500}}
@media print{{body{{background:#fff}}}}</style></head><body>
<h1>{month.strftime("%B %Y")} sales report</h1><p style="color:{c["MUTED"]}">Generated by Databased from Square exports.
Voided transactions excluded; refunds netted against sales. Profit uses the expense book (estimates included).</p>
<div style="display:flex;gap:12px;margin:18px 0">{kpis}</div>
<h3>Top items</h3><table><tr><th>Item</th><th style="text-align:right">Units</th><th style="text-align:right">Net sales</th></tr>{rows}</table>
</body></html>"""
