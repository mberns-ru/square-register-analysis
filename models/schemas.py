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
OrgRole = Literal["owner", "admin", "member"]
Permission = Literal["edit_expenses", "view_pnl", "use_analyst", "manage_team"]  # utils/security.py PERMISSIONS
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
    permissions: list[Permission] = Field(default_factory=list)  # owners: all of them; everyone also uploads
    org_id: str | None = None
    org_name: str | None = None
    org_role: OrgRole | None = None  # the caller's role in the organisation (None: not a member of it)


class AccountOut(BaseModel):
    user_id: str
    email: str
    full_name: str = ""
    app_role: AppRole = "user"
    businesses: list[BusinessOut] = Field(default_factory=list)
    must_change_password: bool = False

    @classmethod
    def from_account(cls, acct) -> "AccountOut":
        return cls(user_id=acct.user_id, email=acct.email, full_name=acct.full_name, app_role=acct.app_role,
                   businesses=[BusinessOut(**b) for b in acct.businesses],
                   must_change_password=acct.must_change_password)


class TeamMemberOut(BaseModel):
    user_id: str
    full_name: str | None = None
    email: str
    role: Role
    permissions: list[Permission] = Field(default_factory=list)
    joined_at: datetime


class AccessRequest(BaseModel):
    """Change someone's access at a location: a role (brings its preset switches) and/or the switches."""
    role: Role | None = None
    permissions: list[Permission] | None = None


class LocationAccess(BaseModel):
    business_id: str
    role: Role = "viewer"
    permissions: list[Permission] | None = None  # None: the role's preset


class OrgOut(BaseModel):
    org_id: str
    name: str
    my_role: OrgRole
    locations: int


class PersonLocation(BaseModel):
    business_id: str
    name: str
    role: Role
    permissions: list[Permission]


class PersonOut(BaseModel):
    user_id: str
    email: str
    full_name: str | None = None
    org_role: OrgRole
    locations: list[PersonLocation]
    joined_at: datetime


class AddPersonRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    org_role: OrgRole = "member"
    locations: list[LocationAccess] = Field(default_factory=list)


class CreateAccountRequest(AddPersonRequest):
    full_name: str = Field("", max_length=200)
    send_invite: bool = Field(True, description="Email them a confirmation link (Supabase's 'Confirm signup' "
                                                "email, which can show who invited them and the temporary password)")
    redirect_to: str | None = Field(None, max_length=500, description="Where the link leads (on Redirect URLs)")


class NewAccountOut(BaseModel):
    user_id: str
    email: str
    temporary_password: str | None = Field(None, description="Share it with the person; shown only once. None when "
                                                             "the email already had an account (it was added).")
    existing: bool
    email_sent: bool = False


class PinTable(BaseModel):
    title: str = ""
    columns: list[str]
    rows: list[list[Any]]


class PinRequest(BaseModel):
    page: Literal["Overview", "Items", "Refunds", "Seasonality", "Forecast", "Expenses", "Reports"]
    question: str = Field(min_length=1, max_length=1000)
    answer_text: str = Field("", max_length=20000)
    bars: list[tuple[str, float]] = Field(default_factory=list)
    tables: list[PinTable] = Field(default_factory=list, max_length=10)


class PinOut(PinRequest):
    pin_id: str
    created_by: str | None = None
    created_at: datetime


class OrgRoleRequest(BaseModel):
    role: OrgRole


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


class HistoryTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    start: date | None = None
    end: date | None = None
    provider: str | None = Field(None, pattern=r"^[a-z0-9_]+:[\w.\-]+$")  # "provider:model"
    history: list[HistoryTurn] = Field(default_factory=list, max_length=12)  # earlier turns, oldest first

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
    actual: float | None = None  # what really sold, when the forecast starts in the past


class ForecastOut(BaseModel):
    model: str
    origin: date                       # last day learned from
    start: date | None = None          # first forecast day
    train_start: date | None = None
    data_ends: date | None = None      # last day of data
    days_past_data: int | None = None  # how far the forecast's last day is past the last day of data
    staleness: str | None = None       # ok | warn | far (see services.forecast.staleness)
    range_tested: bool = True
    mape: float | None
    actual_mape: float | None = None
    points: list[ForecastPoint]

    @classmethod
    def from_forecast(cls, fc, data_ends=None) -> "ForecastOut":
        from services.forecast import staleness
        actual = fc.actual if fc.actual is not None else fc.sales * float("nan")
        stale = staleness(data_ends, fc.sales.index[0], fc.sales.index[-1]) if data_ends is not None else None
        return cls(model=fc.model, origin=fc.origin.date(), mape=_clean(float(fc.mape)),
                   start=fc.sales.index[0].date(),
                   train_start=fc.train_start.date() if fc.train_start is not None else None,
                   data_ends=stale.last_data.date() if stale else None,
                   days_past_data=stale.reach_days if stale else None, staleness=stale.level if stale else None,
                   range_tested=fc.range_tested,
                   actual_mape=_clean(float(fc.actual_mape)),
                   points=[ForecastPoint(day=d.date(), sales=fc.sales[d], low=fc.low[d], high=fc.high[d],
                                         last_year=_clean(float(fc.last_year[d])), transactions=fc.transactions[d],
                                         actual=_clean(float(actual[d])))
                           for d in fc.sales.index])


# API: auth --------------------------------------------------------------------------------------------
class SignInRequest(BaseModel):
    email: str
    password: str


class SignUpRequest(BaseModel):
    email: str
    password: str
    confirm: str
    full_name: str
    business_name: str
    redirect_to: str | None = Field(None, max_length=500, description="Where the email confirmation link leads "
                                                                     "afterwards (must be on Supabase's Redirect URLs)")


class PasswordRequest(BaseModel):
    new_password: str
    confirm: str


class EmailRequest(BaseModel):
    email: str


class ResetRequest(BaseModel):
    email: str
    code: str
    new_password: str
    confirm: str


class RefreshRequest(BaseModel):
    refresh_token: str


class TokensOut(BaseModel):
    access_token: str
    refresh_token: str | None = None
    expires_in: int | None = None
    token_type: str = "bearer"


class SessionOut(BaseModel):
    account: AccountOut | None = None
    tokens: TokensOut | None = None
    needs_email_confirmation: bool = False


class NameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class RoleRequest(BaseModel):
    role: str


# API: data ---------------------------------------------------------------------------------------------
class PointOut(BaseModel):
    x: str
    y: float | None


class SeriesOut(BaseModel):
    name: str
    points: list[PointOut]

    @classmethod
    def from_series(cls, name: str, s) -> "SeriesOut":
        def label(k):
            return k.date().isoformat() if isinstance(k, pd.Timestamp) else str(k)
        return cls(name=name, points=[PointOut(x=label(k), y=_clean(float(v)) if v is not None else None)
                                      for k, v in s.items()])

    @classmethod
    def from_pairs(cls, name: str, pairs) -> "SeriesOut":
        return cls(name=name, points=[PointOut(x=str(k), y=float(v)) for k, v in pairs])


class PaceOut(BaseModel):
    ratio: float
    vs_last_year: bool
    comparison: float


class OverviewOut(BaseModel):
    range: DateRange
    net_sales: float
    transactions: int
    prior_net_sales: float
    prior_transactions: int
    expenses: float
    estimated_profit: float
    pace: PaceOut
    daily_net_sales: SeriesOut
    rolling_net_sales: SeriesOut
    weekday_average: SeriesOut
    hourly_sales: SeriesOut
    top_categories: SeriesOut
    dining_options: SeriesOut
    payment_methods: SeriesOut


class ItemsOut(BaseModel):
    range: DateRange
    items: TableOut
    category_share: SeriesOut
    flagged: TableOut
    cost_assumptions: TableOut


class RefundsOut(BaseModel):
    range: DateRange
    amount: float
    prior_amount: float
    count: int
    prior_count: int
    refund_rate: float | None
    same_day_share: float | None
    match_rate: float
    partial_refunds: int
    monthly: TableOut
    reasons: TableOut
    by_daypart: SeriesOut
    log: TableOut


class SeasonalityOut(BaseModel):
    range: DateRange
    month_index: SeriesOut
    peak_month: int
    low_month: int
    best_weekday: str | None
    best_weekday_average: float | None
    top_daypart: str
    top_daypart_share: float
    monthly_sales: SeriesOut
    weekday_hour: TableOut
    daypart_mix: TableOut


class PnlOut(BaseModel):
    range: DateRange
    net_sales: float
    processing_fees: float
    operating_expenses: float
    estimated_profit: float
    monthly: TableOut


class QualityOut(BaseModel):
    transactions: LoadReportOut | None
    items: LoadReportOut | None


class UploadResultOut(BaseModel):
    file_name: str
    kind: UploadKind
    saved: int
    rejected: int
    replaced: bool
    error: str | None = None
    reasons: dict[str, int] = Field(default_factory=dict, description="Why rows were rejected: {reason: count}")


class ExpenseIn(BaseModel):
    category: str = "Other"
    description: str = ""
    vendor: str = ""
    amount: float = Field(ge=0)
    frequency: Frequency = "One-time"
    start_date: date
    end_date: date | None = None
    status: ExpenseStatus = "Estimated"
    receipt: str | None = None  # stored receipt path (<business_id>/...), from POST .../expenses/receipts

    def to_book_row(self) -> dict:
        return {"Category": self.category, "Description": self.description, "Vendor": self.vendor,
                "Amount": self.amount, "Frequency": self.frequency, "Start Date": self.start_date,
                "End Date": self.end_date, "Status": self.status, "Receipt": self.receipt}

    @classmethod
    def from_book_row(cls, r: dict) -> "ExpenseIn":
        r = {k: _clean(v) for k, v in r.items()}
        return cls(category=r["Category"] or "Other", description=r["Description"] or "", vendor=r["Vendor"] or "",
                   amount=r["Amount"], frequency=r["Frequency"], start_date=r["Start Date"],
                   end_date=r["End Date"], status=r["Status"] or "Estimated", receipt=r.get("Receipt") or None)


class DraftRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class DraftOut(BaseModel):
    vendor: str
    stated_total: float | None
    lines: TableOut
    priced_total: float
    unaccounted: float | None
    issues: list[str]
