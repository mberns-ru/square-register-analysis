"""Demand forecast (any registered model), staffing grid and prep list."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status

import config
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


_START = Query(None, description="First day to forecast (default: today). A day inside the data is forecast from "
                                 "the sales before it; a later one learns from all the data.")


@router.get("", response_model=ForecastOut)
def forecast(ds: dict = Depends(business_data), horizon: int = Query(30, ge=1, le=120),
             model: str | None = Query(None, description="Any name from GET /api/models (default: FORECAST_DEFAULT)"),
             learn_days: int | None = Query(None, ge=28, le=3660, description="Days of history to learn from "
                                                                             "(default: all of it)"),
             start: date | None = _START):
    """Forecast `horizon` days from `start`. `staleness` is warn or far when the forecast reaches more than
    90 or 365 days past the last day of data."""
    model = model or config.get_settings().forecast_default
    daily = _daily(ds)
    return ForecastOut.from_forecast(svc.sales_forecast(daily, horizon, _model(model), train_days=learn_days,
                                                        start=start or date.today()),
                                     data_ends=daily.index.max())


@router.get("/staffing", response_model=TableOut)
def staffing(ds: dict = Depends(business_data), start: date | None = _START):
    daily = _daily(ds)
    grid = svc.staffing_grid(ds["tx"], daily["Transactions"], daily.index.max(), start=start or date.today())
    return TableOut.from_frame("Expected transactions, first week", grid.reset_index(names="weekday"))


@router.get("/prep", response_model=SeriesOut)
def prep(ds: dict = Depends(business_data), days: int = Query(7, ge=1, le=28), model: str = Query(DEFAULT_FORECASTER),
         start: date | None = _START):
    if ds["items"].empty:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No item data yet. Upload item exports.")
    origin = min(_daily(ds).index.max(), ds["items"]["Day"].max())
    return SeriesOut.from_pairs(f"expected units, first {days} days",
                                svc.prep_list(ds["items"], origin, _model(model), days=days,
                                              start=start or date.today()))


@router.get("/compare", response_model=TableOut)
def compare(ds: dict = Depends(business_data), horizon: int = Query(28, ge=7, le=28)):
    """Backtest error of every registered model on this business's data (lower is better; seasonal_naive is the
    baseline). Computed once per data load."""
    _daily(ds)
    return TableOut.from_frame("Model comparison", svc.compare_models_cached(ds, horizon))


meta_router = APIRouter(tags=["meta"])


@meta_router.get("/models")
def models() -> dict:
    """Registered forecasting and anomaly algorithms."""
    return available()
