"""Pydantic models: rows as written to the database, and the request/response shapes of the API.

Row models mirror supabase/migrations (tests/db/test_models.py checks their fields against the real tables), and
their validators repeat the tables' CHECK constraints so bad data is caught before a round trip.
API models are built from what the services return (from_answer, from_forecast, ...).
"""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Role = Literal["owner", "manager", "viewer"]          # per-business membership
AppRole = Literal["user", "admin"]
ViewRole = Literal["owner", "manager", "viewer", "admin"]  # "admin": an app admin viewing any business
EventType = Literal["Payment", "Refund"]
TxStatus = Literal["Complete", "Voided"]
Frequency = Literal["One-time", "Weekly", "Monthly", "Yearly"]
ExpenseStatus = Literal["Estimated", "Confirmed", "Document-backed"]
UploadKind = Literal["transactions", "items"]


def _clean(v: Any) -> Any:
    """NaN / NaT / pandas timestamps -> JSON-friendly values."""
    if v is None or (isinstance(v, float) and math.isnan(v)) or v is pd.NaT:
        return None
    if isinstance(v, pd.Timestamp):
        return v.isoformat()
    if hasattr(v, "item"):  # numpy scalars
        return v.item()
    return v


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid")

    def to_db(self) -> dict:
        """JSON-ready dict for supabase-py inserts (dates as ISO strings, UUIDs as text)."""
        return self.model_dump(mode="json", exclude_none=True)


# Rows ---------------------------------------------------------------------------------------------
class UploadBatchRow(Row):
    business_id: UUID
    kind: UploadKind
    file_name: str = Field(min_length=1)
    period_start: date | None = None
    period_end: date | None = None
    row_count: int = Field(0, ge=0)
    rejected_count: int = Field(0, ge=0)
    storage_path: str | None = None


class TransactionRow(Row):
    business_id: UUID
    transaction_id: str = Field(min_length=1)
    payment_id: str | None = None
    event_type: EventType
    status: TxStatus = "Complete"
    sold_at: datetime
    gross_sales: float = 0
    discounts: float = 0
    service_charges: float = 0
    net_sales: float = 0
    gift_card_sales: float = 0
    tax: float = 0
    tip: float = 0
    partial_refunds: float = 0
    total_collected: float = 0
    fees: float = 0
    net_total: float = 0
    card_amount: float = 0
    cash_amount: float = 0
    gift_card_amount: float = 0
    other_tender_amount: float = 0
    source: str | None = None
    channel: str | None = None
    location: str | None = None
    dining_option: str | None = None
    refund_reason: str | None = None
    refunded_payment_id: str | None = None
    customer_id: str | None = None
    deposit_id: str | None = None
    staff_id: str | None = None
    register_id: str | None = None
    batch_id: UUID | None = None

    @model_validator(mode="after")
    def _only_refunds_reference_a_payment(self):
        if self.event_type != "Refund" and self.refunded_payment_id is not None:
            raise ValueError("only refunds can have refunded_payment_id")
        return self


class LineItemRow(Row):
    business_id: UUID
    transaction_id: str = Field(min_length=1)
    sold_at: datetime
    event_type: EventType = "Payment"
    item_name: str = Field(min_length=1)
    category: str | None = None
    price_point: str | None = None
    quantity: float = 0
    gross_sales: float = 0
    discounts: float = 0
    net_sales: float = 0
    tax: float = 0
    modifiers_applied: str | None = None
    dining_option: str | None = None
    batch_id: UUID | None = None


class ExpenseRow(Row):
    business_id: UUID
    incurred_on: date
    ends_on: date | None = None
    frequency: Frequency = "One-time"
    category: str = "Other"
    vendor: str | None = None
    description: str | None = None
    amount: float = Field(ge=0)
    status: ExpenseStatus = "Estimated"
    document_path: str | None = None

    @model_validator(mode="after")
    def _checks(self):
        if self.ends_on is not None and self.ends_on < self.incurred_on:
            raise ValueError("ends_on must be on or after incurred_on")
        if self.status == "Document-backed" and not self.document_path:
            raise ValueError("Document-backed expenses need the stored document (document_path)")
        return self

    @classmethod
    def from_book(cls, business_id: UUID | str, r: dict, document_path: str | None = None) -> "ExpenseRow":
        """From an expense-book row (services.expenses.COLUMNS)."""
        r = {k: _clean(v) for k, v in r.items()}
        return cls(business_id=business_id, incurred_on=r["Start Date"], ends_on=r.get("End Date"),
                   frequency=r["Frequency"], category=r.get("Category") or "Other", vendor=r.get("Vendor") or None,
                   description=r.get("Description") or None, amount=r["Amount"],
                   status=r.get("Status") or "Estimated", document_path=document_path)


class AnalystQuestionRow(Row):
    business_id: UUID
    question: str = Field(min_length=1)
    answer: str | None = None
    calls: list[str] = Field(default_factory=list)
    date_range: str | None = None
    engine: str | None = None


# API ----------------------------------------------------------------------------------------------
class DateRange(BaseModel):
    start: date
    end: date

    @model_validator(mode="after")
    def _ordered(self):
        if self.start > self.end:
            raise ValueError("start must be on or before end")
        return self


class BusinessOut(BaseModel):
    business_id: str
    name: str
    role: ViewRole


class AccountOut(BaseModel):
    user_id: str
    email: str
    full_name: str = ""
    app_role: AppRole = "user"
    businesses: list[BusinessOut] = Field(default_factory=list)

    @classmethod
    def from_account(cls, acct) -> "AccountOut":
        return cls(user_id=acct.user_id, email=acct.email, full_name=acct.full_name, app_role=acct.app_role,
                   businesses=[BusinessOut(**b) for b in acct.businesses])


class TeamMemberOut(BaseModel):
    user_id: str
    full_name: str | None = None
    email: str
    role: Role
    joined_at: datetime


class AddMemberRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role: Role = "viewer"


class TableOut(BaseModel):
    title: str
    columns: list[str]
    rows: list[list[Any]]

    @classmethod
    def from_frame(cls, title: str, df: pd.DataFrame) -> "TableOut":
        return cls(title=title, columns=[str(c) for c in df.columns],
                   rows=[[_clean(v) for v in row] for row in df.itertuples(index=False, name=None)])


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    start: date | None = None
    end: date | None = None
    provider: str | None = Field(None, pattern=r"^[a-z0-9_]+:[\w.\-]+$")  # "provider:model"

    @field_validator("question")
    @classmethod
    def _strip(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("question is empty")
        return v.strip()


class AnswerOut(BaseModel):
    text: str
    calls: list[str]
    engine: str
    range_note: str = ""
    tables: list[TableOut] = Field(default_factory=list)

    @classmethod
    def from_answer(cls, a) -> "AnswerOut":
        return cls(text=a.text, calls=a.calls, engine=a.engine, range_note=a.range_note,
                   tables=[TableOut.from_frame(t, df) for t, df in a.tables])


class LoadReportOut(BaseModel):
    files: int
    rows_read: int
    rows_kept: int
    unreadable: list[str]
    bad_dates: int
    duplicates: int
    voided: int
    extra: dict[str, int]

    @classmethod
    def from_report(cls, rep) -> "LoadReportOut":
        return cls(**{f: getattr(rep, f) for f in cls.model_fields})


class ForecastPoint(BaseModel):
    day: date
    sales: float
    low: float
    high: float
    last_year: float | None
    transactions: float


class ForecastOut(BaseModel):
    model: str
    origin: date
    mape: float | None
    points: list[ForecastPoint]

    @classmethod
    def from_forecast(cls, fc) -> "ForecastOut":
        return cls(model=fc.model, origin=fc.origin.date(), mape=_clean(float(fc.mape)),
                   points=[ForecastPoint(day=d.date(), sales=fc.sales[d], low=fc.low[d], high=fc.high[d],
                                         last_year=_clean(float(fc.last_year[d])), transactions=fc.transactions[d])
                           for d in fc.sales.index])
