"""Seasonal patterns: month index, monthly sales, weekday x hour, daypart mix."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from endpoints.deps import context
from models.schemas import DateRange, SeasonalityOut, SeriesOut, TableOut
from services import seasonality as svc
from services.ingestion import Ctx
from utils.constants import WEEKDAYS

router = APIRouter(prefix="/businesses/{business_id}/seasonality", tags=["pages"])


@router.get("", response_model=SeasonalityOut)
def seasonality(ctx: Ctx = Depends(context)):
    sm = svc.summary(ctx.daily_all, ctx.daily, ctx.tx)
    wh = svc.weekday_hour(ctx.tx, ctx.start, ctx.end)
    wh.index = WEEKDAYS
    wh.columns = [f"{int(h):02d}:00" for h in wh.columns]
    return SeasonalityOut(
        range=DateRange(start=ctx.start, end=ctx.end), month_index=SeriesOut.from_series("index", sm.month_index),
        peak_month=int(sm.peak_month), low_month=int(sm.low_month), best_weekday=sm.best_weekday,
        best_weekday_average=sm.best_weekday_avg, top_daypart=sm.top_daypart, top_daypart_share=sm.top_daypart_share,
        monthly_sales=SeriesOut.from_series("net sales", svc.monthly_sales(ctx.daily_all)),
        weekday_hour=TableOut.from_frame("Net sales per week", wh.reset_index(names="weekday")),
        daypart_mix=TableOut.from_frame("Daypart share %", svc.daypart_mix_by_month(ctx.tx_all, ctx.end).reset_index(names="month")),
    )
