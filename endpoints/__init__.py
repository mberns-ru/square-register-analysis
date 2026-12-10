"""All API routes, mounted under /api by main.py."""

from fastapi import APIRouter

from endpoints import (analyst, auth, expenses, forecast, items, orgs, overview, pins, refunds, reports, seasonality,
                       uploads, users)

api_router = APIRouter(prefix="/api")
for module in (auth, users, orgs, pins, uploads, overview, items, expenses, refunds, forecast, seasonality, reports, analyst):
    api_router.include_router(module.router)
api_router.include_router(forecast.meta_router)
api_router.include_router(uploads.data_router)
api_router.include_router(analyst.models_router)
