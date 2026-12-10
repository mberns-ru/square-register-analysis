"""Uploading Square exports (saved to the business; re-uploading a month replaces it) and the upload history."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status

import config
from endpoints.deps import Access, business_access, business_data, invalidate, uploader
from models.repositories import uploads as upload_repo
from models.schemas import UploadResultOut
from services import dataset

router = APIRouter(prefix="/businesses/{business_id}/uploads", tags=["uploads"])


@router.post("", response_model=list[UploadResultOut])
async def upload(transactions: list[UploadFile] = File(default=[]), items: list[UploadFile] = File(default=[]),
                 access: Access = Depends(uploader)):
    """Save transaction and item CSVs (transactions are saved first). Each file is all-or-nothing; the result
    says what was saved, rejected (with reasons in the upload history) or replaced."""
    if not transactions and not items:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Attach at least one CSV as 'transactions' or 'items'.")
    tx, it, total = [], [], 0
    for files, out in ((transactions, tx), (items, it)):
        for f in files:
            data = await f.read()
            total += len(data)
            out.append((f.filename or "upload.csv", data))
    limit = config.get_settings().max_upload_mb
    if total > limit * 1024 * 1024:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"Uploads are limited to {limit} MB per request.")
    results = dataset.save_uploads(access.client, access.business_id, tx, it)
    invalidate(access.business_id)
    return [UploadResultOut(**vars(r)) for r in results]


@router.get("/latest")
def latest(access: Access = Depends(business_access)) -> dict:
    """A fingerprint of the newest upload: clients compare it with the one their data was loaded at and reload
    when it changes (someone uploaded)."""
    return {"stamp": upload_repo.latest_stamp(access.client, access.business_id)}


@router.get("")
def history(access: Access = Depends(business_access)) -> list[dict]:
    """Every saved upload, with rejected-row counts by reason."""
    return upload_repo.history(access.client, access.business_id)


data_router = APIRouter(prefix="/businesses/{business_id}/data", tags=["uploads"])


@data_router.get("/{kind}.csv", response_class=Response)
def saved_rows(kind: str, ds: dict = Depends(business_data)):
    """Every saved transaction or item row in the shape the dashboard computes from (for API clients such as the
    Streamlit app). Voided transactions are excluded."""
    if kind not in ("transactions", "items"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Use transactions.csv or items.csv.")
    frame = ds["tx"] if kind == "transactions" else ds["items"]
    return Response(dataset.frame_to_csv(frame, kind), media_type="text/csv")
