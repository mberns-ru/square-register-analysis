"""Profit & loss, CSV exports, the printable monthly report and data quality."""

from __future__ import annotations

import re

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import HTMLResponse, Response

from endpoints.deps import Access, business_access, business_data, context, pnl_reader
from models.schemas import DateRange, LoadReportOut, PnlOut, QualityOut, TableOut
from services import expenses
from services import reports as svc
from services.ingestion import Ctx
from utils.colors import mix, readable
from utils.export import to_csv_bytes

router = APIRouter(prefix="/businesses/{business_id}/reports", tags=["reports"])

# The app's default (Lavender) scheme, computed the same way frontend/theme.py builds it
_PRIMARY = "#5B5BD6"
_BGS = ["#E6EAFB", mix(_PRIMARY, "#FFFFFF", 0.93), "#FFFFFF"]  # canvas, tint, card: text must read on all three
REPORT_COLORS = {"GOOD": "#3BA776", "BAD": "#E0644A", "MUTED": readable(mix(_PRIMARY, "#8A8A8A", 0.8), _BGS),
                 "CANVAS": "#E6EAFB", "INK": readable(mix(_PRIMARY, "#1A1A1A", 0.8), _BGS, target=7),
                 "GRID": mix(_PRIMARY, "#FFFFFF", 0.91)}


@router.get("/pnl", response_model=PnlOut)
def pnl(ctx: Ctx = Depends(context), access: Access = Depends(pnl_reader)):
    pl = svc.profit_and_loss(ctx.daily, ctx.start, ctx.end, expenses.load_book(access.client, access.business_id))
    return PnlOut(range=DateRange(start=ctx.start, end=ctx.end), net_sales=pl["Net Sales"].sum(),
                  processing_fees=pl["Processing Fees"].sum(), operating_expenses=pl["Operating Expenses"].sum(),
                  estimated_profit=pl["Profit"].sum(),
                  monthly=TableOut.from_frame("Monthly P&L", svc.monthly(pl).reset_index(names="month")))


@router.get("/daily.csv", response_class=Response)
def daily_csv(ctx: Ctx = Depends(context)):
    return Response(to_csv_bytes(svc.daily_summary(ctx.daily, ctx.window), index=True), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="daily_summary.csv"'})


@router.get("/monthly/{month}.html", response_class=HTMLResponse)
def monthly_report(month: str, ds: dict = Depends(business_data), access: Access = Depends(pnl_reader)):
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):  # pandas would also accept e.g. "July"
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "month must look like 2026-07")
    period = pd.Period(month, "M")
    if ds["daily"].empty:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No sales data yet.")
    full = svc.full_month_pl(ds["daily"], expenses.load_book(access.client, access.business_id))
    return HTMLResponse(svc.month_report_html(ds["tx"], ds["items"], period, full, REPORT_COLORS))


@router.get("/quality", response_model=QualityOut)
def quality(ds: dict = Depends(business_data)):
    rep = lambda r: LoadReportOut.from_report(r) if r is not None else None  # noqa: E731
    return QualityOut(transactions=rep(ds["tx_report"]), items=rep(ds["items_report"]))
