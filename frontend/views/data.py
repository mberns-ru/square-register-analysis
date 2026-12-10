"""Data page: what's loaded first (totals and a month-by-month coverage calendar), and, beside it, adding Square
exports: pick, review, then save (signed in) or load for this session (local mode). Nothing is saved until the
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
from utils.dates import file_period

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


def _coverage_html(tx_months: set[str], item_months: set[str]) -> str:
    """A year x month calendar: a filled square for each month loaded (both kinds, or only one)."""
    months = tx_months | item_months
    years = range(int(min(months)[:4]), int(max(months)[:4]) + 1)
    head = "".join(f"<th>{calendar.month_abbr[m][:1]}</th>" for m in range(1, 13))
    rows = []
    for y in years:
        cells = []
        for m in range(1, 13):
            ym = f"{y}-{m:02d}"
            kind, tip = (("both", t("Both")) if ym in tx_months and ym in item_months else
                         ("tx", t("Transactions only")) if ym in tx_months else
                         ("items", t("Items only")) if ym in item_months else ("none", t("Not loaded")))
            cells.append(f'<td><span class="cov {kind}" title="{calendar.month_abbr[m]} {y}: {T.esc(tip)}"></span></td>')
        rows.append(f"<tr><th class='yr'>{y}</th>{''.join(cells)}</tr>")
    legend = (f'<div class="cov-legend"><span><i class="cov both"></i>{t("Both")}</span>'
              f'<span><i class="cov tx"></i>{t("Transactions only")}</span>'
              f'<span><i class="cov items"></i>{t("Items only")}</span>'
              f'<span><i class="cov none"></i>{t("Not loaded")}</span></div>')
    return f'<table class="cov-grid"><tr><th></th>{head}</tr>{"".join(rows)}</table>{legend}'


def render() -> None:
    ds = st.session_state.get("_ds") or {}
    tx_all, items_all = ds.get("tx", pd.DataFrame()), ds.get("items", pd.DataFrame())
    tx_months, item_months = _months(tx_all), _months(items_all)
    db, can_upload = session.using_database(), session.can_upload()
    months = tx_months | item_months

    T.page_header(t("Your data"), f"{_month_label(min(months))} – {_month_label(max(months))}" if months
                  else t("Upload your Square exports"))
    if months:
        missing_items = len(tx_months - item_months)
        T.tiles([
            T.tile(t("Transactions"), f"{len(tx_all):,}"),
            T.tile(t("Line items"), f"{len(items_all):,}"),
            T.tile(t("Months covered"), f"{len(months)}",
                   f"{missing_items} {t('without item sales')}" if missing_items else t("All with item sales"),
                   False if missing_items else True),
            T.tile(t("Latest month"), _month_label(max(months)), f"{t('since')} {_month_label(min(months))}"),
        ])
        st.markdown("")

    left, right = st.columns([1.7, 1], gap="medium") if months else (None, st.container())
    if left is not None:
        with left, st.container(key="card_data_months"):
            T.card_header(t("Months loaded"), t("Each square is a month; hover for details"))
            st.markdown(_coverage_html(tx_months, item_months), unsafe_allow_html=True)
            if tx_months - item_months:
                st.caption(t("Months without item sales still count in sales totals; item pages skip them. Upload "
                             "those months' item exports to fill them in."))

    n = st.session_state.setdefault("_uploader_round", 0)  # a new key empties the uploaders after each save
    with right, st.container(key="card_data_upload"):
        T.card_header(t("Add data"), t("Square Dashboard → export Transactions and Item sales as CSV, one file "
                                       "per month. Re-uploading a month replaces it."))
        tx_files = st.file_uploader(t("Transaction CSVs"), type="csv", accept_multiple_files=True, key=f"tx_{n}",
                                    disabled=not can_upload)
        item_files = st.file_uploader(t("Item CSVs"), type="csv", accept_multiple_files=True, key=f"items_up_{n}",
                                      disabled=not can_upload)
        if db and not can_upload:
            st.caption("You're viewing this business as an app admin, so you can see its data but not upload.")
        elif not db:
            st.caption(t("Select every file in the folder at once (Ctrl/Cmd+A). Re-uploading a month is safe: "
                         "duplicates are dropped."))
        if db:
            login.upload_progress()
            login.upload_summary(st.session_state.get("upload_results"))
        elif loaded := st.session_state.get("_local_sources"):
            st.success(f"{t('Loaded for this session')}: {len(loaded[0])} + {len(loaded[1])} CSV",
                       icon=":material/check_circle:")

    tx = [(f.name, f.getvalue()) for f in tx_files or []]
    items = [(f.name, f.getvalue()) for f in item_files or []]
    if tx or items:
        with st.container(key="card_data_review"):
            review = _review(tx, items, tx_months, item_months, db)
            T.card_header(t("Review your selection"), t("Check the files above, then save them to your business.")
                          if db else t("Check the files above, then load them."))
            st.dataframe(review, hide_index=True, width="stretch", height=min(38 + 35 * len(review), 320),
                         column_config={t("File"): st.column_config.TextColumn(width="large")})
            if (review[t("Note")] == t("Needs that month's transactions")).any():
                st.warning(t("Some item files have no transactions for their month. Add those transaction files "
                             "too, or their item rows will be set aside."), icon=":material/warning:")
            label = t("Save to database") if db else t("Load files")
            if st.button(f"{label} · {len(tx) + len(items)}", type="primary", key="confirm_upload",
                         icon=":material/cloud_upload:" if db else ":material/upload:"):
                if db:
                    session.business_dataset(tx, items)  # starts (or queues) the background save
                else:
                    st.session_state._local_sources = (tx, items)
                st.session_state._uploader_round = n + 1
                st.rerun()
