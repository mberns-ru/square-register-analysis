"""Data page: what's loaded, picking and checking Square exports before they're saved (signed in) or loaded for
this session (local mode), which months are covered, and the data quality report. Nothing is saved until the
button is pressed."""

from __future__ import annotations

import calendar
from datetime import date

import pandas as pd
import streamlit as st

from frontend import session
from frontend import theme as T
from frontend.i18n import t
from frontend.views import login
from services import reports as svc
from services.ingestion import LoadReport
from utils.dates import file_period

NO_TX_REASON = "Transaction not loaded (upload that month's transactions export first)"


def _months(df: pd.DataFrame) -> set[str]:
    """'YYYY-MM' of every month with rows."""
    return set() if df.empty else set(df["Day"].dt.strftime("%Y-%m").unique())


def _file_month(name: str) -> str | None:
    """'YYYY-MM' for a one-month Square export name (transactions-2026-07-01-2026-08-01.csv), else None."""
    p = file_period(name)
    if p == name:
        return None
    start, end = date.fromisoformat(p[:10]), date.fromisoformat(p[11:])
    one_month = start.day == 1 and end.day == 1 and (end.year * 12 + end.month) - (start.year * 12 + start.month) == 1
    return f"{start:%Y-%m}" if one_month else None


def _month_label(ym: str | None) -> str:
    return "–" if ym is None else f"{calendar.month_abbr[int(ym[5:])]} {ym[:4]}"


def _review(tx: list, items: list, loaded_tx: set[str], loaded_items: set[str], db: bool) -> pd.DataFrame:
    """One row per picked file, with anything worth knowing before saving it."""
    picked_tx = {_file_month(n) for n, _ in tx} - {None}
    rows = []
    for kind, files, loaded in (("Transactions", tx, loaded_tx), ("Items", items, loaded_items)):
        for name, data in files:
            ym = _file_month(name)
            if kind == "Items" and ym and ym not in picked_tx and ym not in loaded_tx:
                note = t("Needs that month's transactions")
            elif db and ym in loaded:
                note = t("Replaces the saved month")
            else:
                note = ""
            rows.append({t("File"): name, t("Type"): t(kind), t("Month"): _month_label(ym),
                         t("Size"): f"{len(data) / 1e6:.1f} MB", t("Note"): note})
    return pd.DataFrame(rows)


def _coverage(tx_months: set[str], item_months: set[str]) -> pd.DataFrame | None:
    """Years x months: which kinds of export are loaded for each month."""
    months = tx_months | item_months
    if not months:
        return None
    both, tx_only, items_only = t("Both"), t("Transactions only"), t("Items only")
    years = range(int(min(months)[:4]), int(max(months)[:4]) + 1)
    grid = {}
    for y in years:
        row = {}
        for m in range(1, 13):
            ym = f"{y}-{m:02d}"
            row[calendar.month_abbr[m]] = (both if ym in tx_months and ym in item_months else
                                           tx_only if ym in tx_months else items_only if ym in item_months else "")
        grid[str(y)] = row
    return pd.DataFrame.from_dict(grid, orient="index")


def _coverage_style(v: str) -> str:
    if not v:
        return ""
    if v == t("Both"):
        return f"background-color: {T.TINT}; color: {T.INDIGO}; font-weight: 600"
    return f"background-color: {T.ACCENT_TINT}; color: {T.ORANGE}; font-weight: 600"


def _quality(rep: LoadReport | None, label: str) -> None:
    if rep is None:
        st.caption(f"No {label} loaded.")
        return
    st.dataframe(pd.DataFrame(svc.quality_rows(rep), columns=[label.capitalize(), "Count"]), hide_index=True,
                 width="stretch", column_config={label.capitalize(): st.column_config.TextColumn(width="large")})
    if rep.unreadable:
        st.warning("Couldn't read: " + ", ".join(rep.unreadable))


def render() -> None:
    ds = st.session_state.get("_ds") or {}
    tx_all, items_all = ds.get("tx", pd.DataFrame()), ds.get("items", pd.DataFrame())
    tx_months, item_months = _months(tx_all), _months(items_all)
    db, can_upload = session.using_database(), session.can_edit()
    tx_rep, it_rep = ds.get("tx_report"), ds.get("items_report")

    base = tx_all if not tx_all.empty else items_all
    T.page_header(t("Data"), f"{_month_label(min(tx_months | item_months))} – "
                             f"{_month_label(max(tx_months | item_months))}" if not base.empty
                  else t("Upload your Square exports"))
    if not base.empty:
        set_aside = sum(r.rows_read - r.rows_kept for r in (tx_rep, it_rep) if r is not None)
        T.tiles([
            T.tile(t("Transactions"), f"{len(tx_all):,}"),
            T.tile(t("Line items"), f"{len(items_all):,}"),
            T.tile(t("Months loaded"), f"{len(tx_months | item_months)}"),
            T.tile(t("Rows set aside"), f"{set_aside:,}", t("See Data quality below") if set_aside else None, False),
        ])

    n = st.session_state.setdefault("_uploader_round", 0)  # a new key empties the uploaders after each save
    with st.container(key="card_data_upload"):
        T.card_header(t("Square exports"), t("Export Transactions and Item sales from the Square Dashboard as CSV, "
                                             "one file per month, and select them all here."))
        c1, c2 = st.columns(2)
        tx_files = c1.file_uploader(t("Transaction CSVs"), type="csv", accept_multiple_files=True, key=f"tx_{n}",
                                    disabled=not can_upload)
        item_files = c2.file_uploader(t("Item CSVs"), type="csv", accept_multiple_files=True, key=f"items_up_{n}",
                                      disabled=not can_upload)
        if db:
            st.caption("Uploads are saved to your business. Re-uploading a month replaces it." if can_upload else
                       f"Your role ({session.current_business()['role']}) can see the data but not upload. "
                       "Ask an owner or manager.")
        else:
            st.caption(t("Select every file in the folder at once (Ctrl/Cmd+A). Re-uploading a month is safe: "
                         "duplicates are dropped."))

        tx = [(f.name, f.getvalue()) for f in tx_files or []]
        items = [(f.name, f.getvalue()) for f in item_files or []]
        if tx or items:
            review = _review(tx, items, tx_months, item_months, db)
            st.markdown(f"**{t('Review your selection')}**")
            st.dataframe(review, hide_index=True, width="stretch", height=min(38 + 35 * len(review), 320),
                         column_config={t("File"): st.column_config.TextColumn(width="large")})
            if (review[t("Note")] == t("Needs that month's transactions")).any():
                st.warning(t("Some item files have no transactions for their month. Add those transaction files "
                             "too, or their item rows will be set aside."), icon=":material/warning:")
            st.caption(t("Check the files above, then save them to your business.") if db
                       else t("Check the files above, then load them."))
            label = t("Save to database") if db else t("Load files")
            if st.button(f"{label} · {len(tx) + len(items)}", type="primary", key="confirm_upload",
                         icon=":material/cloud_upload:" if db else ":material/upload:"):
                if db:
                    session.business_dataset(tx, items)  # starts (or queues) the background save
                else:
                    st.session_state._local_sources = (tx, items)
                st.session_state._uploader_round = n + 1
                st.rerun()

        if db:
            login.upload_progress()
            login.upload_summary(st.session_state.get("upload_results"))
        elif loaded := st.session_state.get("_local_sources"):
            st.success(f"{t('Loaded for this session')}: {len(loaded[0])} + {len(loaded[1])} CSV",
                       icon=":material/check_circle:")

    grid = _coverage(tx_months, item_months)
    if grid is not None:
        with st.container(key="card_data_months"):
            T.card_header(t("Months loaded"), t("Which months have transactions and item sales"))
            st.dataframe(grid.style.map(_coverage_style), width="stretch")

    if tx_rep is not None or it_rep is not None:
        with st.container(key="card_quality"):
            T.card_header(t("Data quality"), t("Rejected rows are surfaced here, not silently dropped"))
            unmatched = it_rep.extra.get(NO_TX_REASON, 0) if it_rep is not None else 0
            if unmatched:
                st.info(f"{unmatched:,} " + t("item rows belong to months without transactions. Upload those "
                                               "months' transaction files, then the item files again."),
                        icon=":material/info:")
            q1, q2 = st.columns(2)
            with q1:
                _quality(tx_rep, "transactions")
            with q2:
                _quality(it_rep, "items")
