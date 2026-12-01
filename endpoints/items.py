"""Item performance with estimated margins (cost % per category, 30% unless given)."""

from __future__ import annotations

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, status

from endpoints.deps import context
from models.schemas import DateRange, ItemsOut, SeriesOut, TableOut
from services import items as svc
from services.ingestion import Ctx

router = APIRouter(prefix="/businesses/{business_id}/items", tags=["pages"])


def _cost(spec: str | None, categories: list[str]) -> pd.DataFrame:
    table = svc.cost_table(categories)
    for part in filter(None, (spec or "").split(",")):
        name, _, pct = part.rpartition(":")
        try:
            value = float(pct)
        except ValueError:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"cost must look like 'Coffee:25,Bakery:35' ({part!r})")
        table.loc[table["Category"] == name.strip(), "Cost %"] = value
    return table


@router.get("", response_model=ItemsOut)
def items(ctx: Ctx = Depends(context),
          cost: str | None = Query(None, description="Cost % per category, e.g. 'Coffee:25,Bakery:35' (default 30)")):
    if not ctx.has_items:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No item data in this range. Upload item exports.")
    cost_table = _cost(cost, sorted(svc.with_category_labels(ctx.items)["Category"].unique()))
    tbl = svc.item_table(ctx.items, cost_table)
    return ItemsOut(range=DateRange(start=ctx.start, end=ctx.end),
                    items=TableOut.from_frame("Items", tbl.sort_values("Net", ascending=False)),
                    category_share=SeriesOut.from_series("item net sales", svc.category_share(tbl)),
                    flagged=TableOut.from_frame("Sells well, earns little", svc.flagged(tbl)),
                    cost_assumptions=TableOut.from_frame("Cost %", cost_table))
