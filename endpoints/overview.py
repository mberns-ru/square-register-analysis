"""The Overview page's figures for a date range."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from endpoints.deps import Access, business_access, context
from models.schemas import DateRange, OverviewOut, PaceOut, SeriesOut
from services import expenses
from services import overview as svc
from services.ingestion import Ctx

router = APIRouter(prefix="/businesses/{business_id}/overview", tags=["pages"])


@router.get("", response_model=OverviewOut)
def overview(ctx: Ctx = Depends(context), access: Access = Depends(business_access)):
    h = svc.headline(ctx.daily, ctx.daily_all, ctx.start, ctx.end, expenses.load_book(access.client, access.business_id))
    p = svc.pace(h)
    return OverviewOut(
        range=DateRange(start=ctx.start, end=ctx.end), net_sales=h.net, transactions=int(h.transactions),
        prior_net_sales=h.prior_net, prior_transactions=int(h.prior_transactions), expenses=h.expenses_total,
        estimated_profit=h.profit, pace=PaceOut(ratio=p.ratio, vs_last_year=p.vs_last_year, comparison=p.comparison),
        daily_net_sales=SeriesOut.from_series("net sales", ctx.daily["Net Sales"]),
        rolling_net_sales=SeriesOut.from_series(f"{ctx.window}-day average", svc.rolling(ctx.daily["Net Sales"], ctx.window)),
        weekday_average=SeriesOut.from_series("average per open day", svc.weekday_average(ctx.daily)),
        hourly_sales=SeriesOut.from_series("net sales by hour", svc.hourly_sales(ctx.tx)),
        top_categories=SeriesOut.from_series("category net sales", svc.top_categories(ctx.items) if ctx.has_items else {}),
        dining_options=SeriesOut.from_pairs("payments", svc.dining_mix(ctx.tx)),
        payment_methods=SeriesOut.from_pairs("amount collected", svc.tender_mix(ctx.tx)),
    )
