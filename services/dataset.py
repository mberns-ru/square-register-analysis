"""A business's sales data in the database: saving export files, and loading everything back in the same shape
services.ingestion.load_dataset() produces from CSVs, so every page and metric works unchanged on either source.

Mapping between Square's export columns and core.transactions / core.line_items lives here.
"""

from __future__ import annotations

from collections import Counter

import math
from dataclasses import dataclass, field

import pandas as pd

from models.repositories import businesses, line_items, transactions, uploads
from services.ingestion import (MONEY_COLS, REJECT_BAD_DATE, REJECT_DUPLICATE, REJECT_DUPLICATE_ID, LoadReport,
                                PreparedUpload, Source, daily_table, prepare_upload, report_extras)
from utils.timeparts import daypart, parse_hour

# Square export column -> core.transactions column (money columns are numbers, the rest text)
TX_COLUMNS = {
    "Transaction ID": "transaction_id", "Payment ID": "payment_id", "Event Type": "event_type",
    "Gross Sales": "gross_sales", "Discounts": "discounts", "Service Charges": "service_charges",
    "Net Sales": "net_sales", "Gift Card Sales": "gift_card_sales", "Tax": "tax", "Tip": "tip",
    "Partial Refunds": "partial_refunds", "Total Collected": "total_collected", "Fees": "fees",
    "Net Total": "net_total", "Card": "card_amount", "Cash": "cash_amount", "Square Gift Card": "gift_card_amount",
    "Source": "source", "Channel": "channel", "Location": "location", "Dining Option": "dining_option",
    "Refund Reason": "refund_reason", "Customer ID": "customer_id", "Deposit ID": "deposit_id",
    "Staff Name": "staff_id",
}
OTHER_TENDER = ["Other Tender", "Cash App"]  # stored together as other_tender_amount
ITEM_COLUMNS = {
    "Transaction ID": "transaction_id", "Event Type": "event_type", "Item": "item_name", "Category": "category",
    "Price Point Name": "price_point", "Qty": "quantity", "Gross Sales": "gross_sales", "Discounts": "discounts",
    "Net Sales": "net_sales", "Tax": "tax", "Dining Option": "dining_option",
}
EVENT_TYPES = {"Payment", "Refund"}
REJECT_EVENT = "Unsupported event type"


def _value(v):
    """JSON-safe: NaN -> None, '' -> None, numpy -> Python."""
    if v is None or (isinstance(v, float) and math.isnan(v)) or (isinstance(v, str) and v == ""):
        return None
    return v.item() if hasattr(v, "item") else v


def _sold_local(df: pd.DataFrame) -> pd.Series:
    """'YYYY-MM-DDTHH:MM:SS' in the business's local time (the database converts it with the business timezone)."""
    time = df["Time"] if "Time" in df.columns else pd.Series("00:00:00", index=df.index)
    return df["Date"].dt.strftime("%Y-%m-%d") + "T" + time.where(time != "", "00:00:00")


def _unsupported_events(p: PreparedUpload) -> tuple[pd.DataFrame, list[dict]]:
    if "Event Type" not in p.rows.columns:
        return p.rows, []
    bad = ~p.rows["Event Type"].isin(EVENT_TYPES)
    rej = [{"row_number": int(n), "reason": REJECT_EVENT, "data": p.raw[int(n) - 1]} for n in p.rows.loc[bad, "row_number"]]
    return p.rows[~bad], rej


def transaction_records(df: pd.DataFrame) -> list[dict]:
    out = pd.DataFrame({"row_number": df["row_number"], "sold_local": _sold_local(df)})
    for src, dst in TX_COLUMNS.items():
        out[dst] = df[src] if src in df.columns else (0.0 if src in MONEY_COLS else None)
    out["status"] = df["Transaction Status"].where(df["Transaction Status"] == "Voided", "Complete") \
        if "Transaction Status" in df.columns else "Complete"
    out["other_tender_amount"] = sum(df[c] for c in OTHER_TENDER if c in df.columns) if \
        any(c in df.columns for c in OTHER_TENDER) else 0.0
    return [{k: _value(v) for k, v in r.items()} for r in out.to_dict("records")]


def item_records(df: pd.DataFrame) -> list[dict]:
    out = pd.DataFrame({"row_number": df["row_number"], "sold_local": _sold_local(df)})
    for src, dst in ITEM_COLUMNS.items():
        out[dst] = df[src] if src in df.columns else None
    out["event_type"] = out["event_type"].fillna("Payment")
    return [{k: _value(v) for k, v in r.items()} for r in out.to_dict("records")]


@dataclass
class UploadResult:
    file_name: str
    kind: str
    saved: int = 0          # rows stored in the core tables
    rejected: int = 0       # rows recorded as rejected (with reasons)
    replaced: bool = False  # an earlier upload of the same period was replaced
    error: str | None = None
    reasons: dict = field(default_factory=dict)  # why rows were rejected: {reason: count}


NO_SALE_YET = "Item rows whose sale isn't uploaded yet (upload that month's transactions export, then the items again)"


def _ingest_retrying(ingest, attempts: int = 2):
    """Save, trying once more if the database is too busy to answer in time. Safe to repeat: saving a file again
    replaces what the first try saved (same period, or same file name), so a try that finished unseen isn't doubled."""
    import httpx

    for attempt in range(attempts):
        try:
            return ingest()
        except httpx.TimeoutException:
            if attempt == attempts - 1:
                raise


def save_upload(client, business_id: str, name: str, src, kind: str) -> UploadResult:
    """Clean one export file and save it (all or nothing). Errors are returned, not raised."""
    try:
        p = prepare_upload(name, src, kind)
        rows, extra_rejected = _unsupported_events(p)
        records = transaction_records(rows) if kind == "transactions" else item_records(rows)
        rejected = p.rejected + extra_rejected
        raw = [{k: _value(v) for k, v in r.items()} for r in p.raw]
        res = _ingest_retrying(lambda: uploads.ingest(client, business_id, kind, name, p.period_start, p.period_end,
                                                      raw, rejected, records))
        reasons = dict(Counter(r["reason"] for r in rejected))
        if (unmatched := res["rejected"] - len(rejected)) > 0:  # set aside by the database itself
            reasons[NO_SALE_YET] = unmatched
        return UploadResult(name, kind, saved=res["saved"], rejected=res["rejected"],
                            replaced=res["replaced_uploads"] > 0, reasons=reasons)
    except Exception as e:  # noqa: BLE001
        return UploadResult(name, kind, error=str(getattr(e, "message", "") or e))


def save_uploads(client, business_id: str, tx_sources: list[Source], item_sources: list[Source]) -> list[UploadResult]:
    """Save every file; transactions first, because line items must reference loaded transactions."""
    return ([save_upload(client, business_id, n, s, "transactions") for n, s in tx_sources]
            + [save_upload(client, business_id, n, s, "items") for n, s in item_sources])


# Loading -------------------------------------------------------------------------------------------
TX_FRAME = ["Date", "Time", *TX_COLUMNS, *OTHER_TENDER, "Transaction Status"]
ITEM_FRAME = ["Date", "Time", *ITEM_COLUMNS]


def _local(sold_at: pd.Series, tz: str) -> pd.DataFrame:
    local = pd.to_datetime(sold_at, utc=True).dt.tz_convert(tz).dt.tz_localize(None)
    return pd.DataFrame({"Date": local.dt.normalize(), "Time": local.dt.strftime("%H:%M:%S")})


def _finish(df: pd.DataFrame) -> pd.DataFrame:
    df["Hour"] = parse_hour(df["Time"])
    df["Daypart"] = daypart(df["Hour"])
    df["Day"] = df["Date"].dt.normalize()
    return df


def transactions_frame(rows: list[dict], tz: str) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    db = pd.DataFrame(rows)
    df = _local(db["sold_at"], tz)
    for src, dst in TX_COLUMNS.items():
        df[src] = db[dst].astype(float) if src in MONEY_COLS else db[dst].fillna("").astype(str)
    df["Other Tender"] = db["other_tender_amount"].astype(float)
    df["Cash App"] = 0.0
    df["Transaction Status"] = db["status"]
    return _finish(df[TX_FRAME])


def items_frame(rows: list[dict], tz: str) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame()
    db = pd.DataFrame(rows)
    df = _local(db["sold_at"], tz)
    for src, dst in ITEM_COLUMNS.items():
        df[src] = db[dst].astype(float) if src in ("Qty", "Gross Sales", "Discounts", "Net Sales", "Tax") \
            else db[dst].fillna("").astype(str)
    return _finish(df[ITEM_FRAME])


def _report(kind: str, history: list[dict], frame: pd.DataFrame, voided: int = 0) -> LoadReport | None:
    batches = [h for h in history if h["kind"] == kind]
    if not batches:
        return None
    reasons: dict[str, int] = {}
    for h in batches:
        for r, n in (h.get("rejected_reasons") or {}).items():
            reasons[r] = reasons.get(r, 0) + n
    rep = LoadReport(files=len(batches), rows_read=sum(h["row_count"] for h in batches), rows_kept=len(frame),
                     bad_dates=reasons.pop(REJECT_BAD_DATE, 0),
                     duplicates=reasons.pop(REJECT_DUPLICATE, 0) + reasons.pop(REJECT_DUPLICATE_ID, 0),
                     voided=voided)
    if not frame.empty:
        report_extras(frame, kind, rep)
    rep.extra.update(reasons)  # anything else that was rejected, by reason
    return rep


def load_business_dataset(client, business_id: str) -> dict:
    """Everything saved for the business, in load_dataset()'s shape: {tx, items, tx_report, items_report, daily}.
    Voided transactions are excluded, as with CSVs."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:  # independent reads, fetched at the same time
        tz_f = pool.submit(businesses.timezone, client, business_id)
        tx_f = pool.submit(transactions.fetch, client, business_id)
        it_f = pool.submit(line_items.fetch, client, business_id)
        hist_f = pool.submit(uploads.history, client, business_id)
        tz = tz_f.result()
        tx, items, history = transactions_frame(tx_f.result(), tz), items_frame(it_f.result(), tz), hist_f.result()
    return {"tx": tx, "items": items,
            "tx_report": _report("transactions", history, tx, transactions.count(client, business_id, "Voided")),
            "items_report": _report("items", history, items),
            "daily": daily_table(tx) if not tx.empty else pd.DataFrame()}



# Sending loaded data over HTTP --------------------------------------------------------------------
_FRAMES = {"transactions": TX_FRAME, "items": ITEM_FRAME}
_NUMERIC = set(MONEY_COLS) | {"Qty", "Gross Sales", "Discounts", "Net Sales", "Tax"}


def frame_to_csv(df: pd.DataFrame, kind: str) -> str:
    """A loaded transactions/items frame as CSV (derived columns are rebuilt on the other side). Floats are
    written at full precision, so frame_from_csv() gives back exactly the same numbers."""
    if df.empty:
        return ",".join(_FRAMES[kind]) + "\n"
    out = df[_FRAMES[kind]].copy()
    out["Date"] = out["Date"].dt.strftime("%Y-%m-%d")
    return out.to_csv(index=False)


def frame_from_csv(text: str, kind: str) -> pd.DataFrame:
    import io
    cols = _FRAMES[kind]
    df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)
    if df.empty:
        return pd.DataFrame()
    for c in cols:
        if c in _NUMERIC:
            df[c] = df[c].astype(float)
    df["Date"] = pd.to_datetime(df["Date"])
    return _finish(df[cols])
