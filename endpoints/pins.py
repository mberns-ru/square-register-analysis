"""Answers pinned from the AI Analyst to a page of a business (shared with everyone who can see it)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from endpoints.deps import Access, analyst_user, business_access
from models.repositories.pins import table_to_json
from models.schemas import PinOut, PinRequest
from services import pins

router = APIRouter(prefix="/businesses/{business_id}/pins", tags=["pins"])


def _out(p: dict) -> PinOut:
    return PinOut(pin_id=p["pin_id"], page=p["page"], question=p["question"], answer_text=p["answer_text"],
                  bars=p["bars"], tables=[table_to_json(t, df) for t, df in p["tables"]],
                  created_by=str(p["created_by"]) if p.get("created_by") else None, created_at=p["created_at"])


@router.get("", response_model=list[PinOut])
def list_pins(access: Access = Depends(business_access)):
    return [_out(p) for p in pins.list_pins(access.client, access.business_id)]


@router.post("", response_model=list[PinOut], status_code=status.HTTP_201_CREATED)
def pin(body: PinRequest, access: Access = Depends(analyst_user)):
    pins.pin(access.client, access.business_id, body.page, body.question, body.answer_text,
             [list(b) for b in body.bars], [t.model_dump() for t in body.tables])
    return [_out(p) for p in pins.list_pins(access.client, access.business_id)]


@router.delete("/{pin_id}", status_code=status.HTTP_204_NO_CONTENT)
def unpin(pin_id: str, access: Access = Depends(business_access)):
    pins.unpin(access.client, pin_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
