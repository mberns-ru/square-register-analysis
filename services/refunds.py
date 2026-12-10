"""Refunds page data: totals vs the prior period, refunds linked to their original payments, reasons, timing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

from utils.constants import DAYPARTS
from utils.dates import filter_range, prior_range


@dataclass
class RefundSummary:
    refunds: pd.DataFrame   # refund rows in the period, with Amount (positive) and Reason
    linked: pd.DataFrame    # refunds joined to their original payment: Paid on, Paid at, Original, Staff, Days to refund
    amount: float
    prior_amount: float
    count: int
    prior_count: int
    payments_net: float     # net sales of payments in the period (refund-rate base)
    same_day_share: float | None  # share refunded the day they were paid (likely ring-up mistakes)
    match_rate: float       # share linked to a payment in the data
    partial_refunds: int


def summary(tx: pd.DataFrame, tx_all: pd.DataFrame, start: date, end: date) -> RefundSummary:
    pay = tx[tx["Event Type"].eq("Payment")]
    ref = tx[tx["Event Type"].eq("Refund")].copy()
    ref["Amount"] = -ref["Net Sales"]
    ref["Reason"] = ref["Refund Reason"].replace("", "No reason given")

    prior = filter_range(tx_all, *prior_range(start, end))
    p_ref = prior[prior["Event Type"].eq("Refund")]

    orig = tx_all[tx_all["Event Type"].eq("Payment")][["Payment ID", "Day", "Time", "Net Sales", "Staff Name"]]
    orig = orig.rename(columns={"Day": "Paid on", "Time": "Paid at", "Net Sales": "Original", "Staff Name": "Staff"})
    linked = ref.merge(orig, on="Payment ID", how="left")
    linked["Days to refund"] = (linked["Day"] - linked["Paid on"]).dt.days

    return RefundSummary(
        refunds=ref, linked=linked, amount=ref["Amount"].sum(), prior_amount=-p_ref["Net Sales"].sum(),
        count=len(ref), prior_count=len(p_ref), payments_net=pay["Net Sales"].sum(),
        same_day_share=(linked["Days to refund"] == 0).mean() if len(linked) else None,
        match_rate=linked["Paid on"].notna().mean() if len(linked) else 0,
        partial_refunds=(tx["Partial Refunds"] != 0).sum(),
    )


def monthly(tx_all: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    """Amount refunded and refund count per month in [start, end]."""
    r = filter_range(tx_all[tx_all["Event Type"].eq("Refund")], start, end)
    return r.groupby(r["Day"].dt.to_period("M").dt.start_time).agg(
        Amount=("Net Sales", lambda s: -s.sum()), Count=("Net Sales", "size"))


def by_reason(refunds: pd.DataFrame) -> pd.DataFrame:
    return refunds.groupby("Reason").agg(Count=("Amount", "size"), Amount=("Amount", "sum")).sort_values(
        "Amount", ascending=False)


def by_daypart(refunds: pd.DataFrame) -> pd.Series:
    return refunds["Daypart"].value_counts().reindex(DAYPARTS).fillna(0)


def refund_log(linked: pd.DataFrame) -> pd.DataFrame:
    """Newest refund first (by day, then time; Payment ID breaks ties so the order never depends on row order)."""
    cols = ["Day", "Time", "Amount", "Reason", "Original", "Paid on", "Days to refund", "Staff", "Payment ID"]
    return linked.sort_values(["Day", "Time", "Payment ID"], ascending=False)[cols].reset_index(drop=True)
