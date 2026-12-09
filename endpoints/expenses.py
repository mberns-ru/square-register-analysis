"""The expense book (read by members, replaced by owners and managers) and drafting purchases from text."""

from __future__ import annotations

import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status

from endpoints.deps import Access, expense_editor, pnl_reader
from models.schemas import DraftOut, DraftRequest, ExpenseIn, TableOut
from services import expenses as svc
from services import receipts

router = APIRouter(prefix="/businesses/{business_id}/expenses", tags=["expenses"])


def _rows(book: pd.DataFrame) -> list[ExpenseIn]:
    return [ExpenseIn.from_book_row(r) for r in book.to_dict("records")]


@router.get("", response_model=list[ExpenseIn])
def get_book(access: Access = Depends(pnl_reader)):
    return _rows(svc.load_book(access.client, access.business_id))


@router.put("", response_model=list[ExpenseIn])
def replace_book(rows: list[ExpenseIn], access: Access = Depends(expense_editor)):
    """Replace the whole book (Document-backed rows are saved as Confirmed until receipt files are stored)."""
    book = pd.DataFrame([r.to_book_row() for r in rows], columns=svc.COLUMNS) if rows else svc.empty_book()
    svc.save_book(access.client, access.business_id, book)
    return _rows(svc.load_book(access.client, access.business_id))


@router.post("/draft", response_model=DraftOut)
def draft(body: DraftRequest, access: Access = Depends(expense_editor)):
    """Turn a plain-language purchase into draft line items (built-in parser; reuses prices from the book).
    Nothing is saved: send the confirmed rows with PUT."""
    d = svc.draft_from_text(body.text, svc.load_book(access.client, access.business_id))
    lines = svc.draft_lines(d["lines"])
    priced, gap, issues = svc.draft_summary(lines, d["stated_total"])
    return DraftOut(vendor=d["vendor"] or "", stated_total=d["stated_total"], lines=TableOut.from_frame("Draft", lines),
                    priced_total=priced, unaccounted=gap, issues=issues)


@router.post("/receipts")
async def store_receipt(file: UploadFile = File(...), access: Access = Depends(expense_editor)) -> dict:
    """Store a receipt (PNG, JPEG, WebP or PDF, up to MAX_RECEIPT_MB). Returns its path: put it in an expense's
    "receipt" (with status Document-backed) and save the book with PUT."""
    data = await file.read()
    try:
        return {"path": receipts.store(access.client, access.business_id, file.filename or "receipt", data,
                                       file.content_type or "")}
    except receipts.ReceiptError as e:
        code = status.HTTP_403_FORBIDDEN if str(e).startswith("Only owners") else status.HTTP_400_BAD_REQUEST
        raise HTTPException(code, str(e)) from e


@router.get("/receipts/url")
def receipt_url(path: str = Query(...), access: Access = Depends(pnl_reader)) -> dict:
    """A link that opens a stored receipt for a few minutes (members of the business)."""
    try:
        return {"url": receipts.view_url(access.client, access.business_id, path)}
    except receipts.ReceiptError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
