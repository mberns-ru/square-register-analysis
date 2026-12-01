"""Refunds: totals vs the prior period, reasons, timing and each refund linked to its payment."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from endpoints.deps import context
from models.schemas import DateRange, RefundsOut, SeriesOut, TableOut
from services import refunds as svc
from services.ingestion import Ctx

router = APIRouter(prefix="/businesses/{business_id}/refunds", tags=["pages"])


@router.get("", response_model=RefundsOut)
def refunds(ctx: Ctx = Depends(context)):
    sm = svc.summary(ctx.tx, ctx.tx_all, ctx.start, ctx.end)
    return RefundsOut(
        range=DateRange(start=ctx.start, end=ctx.end), amount=sm.amount, prior_amount=sm.prior_amount,
        count=sm.count, prior_count=sm.prior_count,
        refund_rate=sm.amount / sm.payments_net if sm.payments_net else None, same_day_share=sm.same_day_share,
        match_rate=sm.match_rate, partial_refunds=int(sm.partial_refunds),
        monthly=TableOut.from_frame("Refunds by month", svc.monthly(ctx.tx_all, ctx.start, ctx.end).reset_index(names="month")),
        reasons=TableOut.from_frame("Refunds by reason", svc.by_reason(sm.refunds).reset_index()),
        by_daypart=SeriesOut.from_series("refunds", svc.by_daypart(sm.refunds)),
        log=TableOut.from_frame("Refund log", svc.refund_log(sm.linked)),
    )
