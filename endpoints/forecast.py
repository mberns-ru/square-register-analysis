"""Demand forecast (any registered model), staffing grid and prep list."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status

from endpoints.deps import business_data
from models.schemas import ForecastOut, SeriesOut, TableOut
from services import forecast as svc
from services.ml.registry import DEFAULT_FORECASTER, FORECASTERS, available

router = APIRouter(prefix="/businesses/{business_id}/forecast", tags=["pages"])


def _daily(ds: dict):
    if ds["daily"].empty:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No sales data yet. Upload your Square exports first.")
    return ds["daily"]


def _model(name: str) -> str:
    if name not in FORECASTERS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Unknown model {name!r}. Available: {sorted(FORECASTERS)}")
    return name


@router.get("", response_model=ForecastOut)
def forecast(ds: dict = Depends(business_data), horizon: int = Query(30, ge=1, le=120),
             model: str = Query(DEFAULT_FORECASTER)):
    return ForecastOut.from_forecast(svc.sales_forecast(_daily(ds), horizon, _model(model)))


@router.get("/staffing", response_model=TableOut)
def staffing(ds: dict = Depends(business_data)):
    daily = _daily(ds)
    grid = svc.staffing_grid(ds["tx"], daily["Transactions"], daily.index.max())
    return TableOut.from_frame("Expected transactions next week", grid.reset_index(names="weekday"))


@router.get("/prep", response_model=SeriesOut)
def prep(ds: dict = Depends(business_data), days: int = Query(7, ge=1, le=28), model: str = Query(DEFAULT_FORECASTER)):
    if ds["items"].empty:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No item data yet. Upload item exports.")
    return SeriesOut.from_pairs(f"expected units, next {days} days",
                                svc.prep_list(ds["items"], _daily(ds).index.max(), _model(model), days=days))


meta_router = APIRouter(tags=["meta"])


@meta_router.get("/models")
def models() -> dict:
    """Registered forecasting and anomaly algorithms."""
    return available()
