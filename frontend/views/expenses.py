from __future__ import annotations

from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend import session
from frontend import controls
from frontend import theme as T
from frontend.i18n import t
from services import expenses as svc
from services.expenses import draft_from_text, draft_summary, empty_book, sample_book
from services.ingestion import Ctx
from utils.constants import EXPENSE_CATEGORIES, FREQUENCIES, STATUSES
from utils.export import to_csv_bytes
from utils.dates import fmt_date

def _set_book(book: pd.DataFrame) -> None:
    """Replace the expense book (saved to the business when signed in); a save error shows on the next run."""
    err = session.set_expense_book(book)
    if err:
        st.session_state.exp_save_error = err


def _queue() -> list[dict]:
    """Purchases read but not yet checked, oldest first. Nothing in here is in the books."""
    return st.session_state.setdefault("exp_queue", [])


def _make_draft(d: dict, doc_name: str | None = None, doc_bytes: bytes | None = None,
                doc_type: str | None = None) -> dict:
    st.session_state.exp_draft_seq = st.session_state.get("exp_draft_seq", 0) + 1
    return {"id": st.session_state.exp_draft_seq, "editing": False,
            "vendor": d.get("vendor") or "", "date": pd.to_datetime(d.get("date"), errors="coerce"),
            "stated_total": d.get("stated_total"), "lines": svc.draft_lines(d.get("lines")), "doc": doc_name,
            "text": d.get("text", ""), "doc_bytes": doc_bytes, "doc_type": doc_type}


def _read(text: str, files: list) -> tuple[list[dict], list[str]]:
    """Every purchase in the typed note and the attached receipts, as drafts (plus any problems to report).
    With an API key Claude reads them; without one the note goes through the built-in parser and receipts are
    attached to empty drafts to fill in by hand."""
    drafts, problems = [], []
    note_with_file = text if len(files) == 1 else ""  # one receipt: the note describes it
    jobs = [(f.name, f.getvalue(), f.type, note_with_file) for f in files]
    if text.strip() and not note_with_file:
        jobs.append((None, None, None, text))
    for name, data, kind, note in jobs:
        found = None
        if session.anthropic_ready():
            try:
                found = svc.read_purchases(note, data, kind, session.anthropic_key(), session.anthropic_model())
            except Exception as e:  # noqa: BLE001
                problems.append(f"Couldn't read {name or 'your note'} ({e}).")
        if found is None:
            found = [draft_from_text(note, session.expense_book())] if note.strip() else [{}]
        if not found:
            problems.append(f"No purchase found in {name or 'your note'}.")
        drafts += [_make_draft(d, name, data, kind) for d in found]
    return drafts, problems


PER_MONTH = {"Monthly": 1.0, "Weekly": 52 / 12, "Yearly": 1 / 12}  # the recurring frequencies, as monthly amounts


def _per(freq: str) -> str:
    return {"Monthly": t("Per month"), "Weekly": t("Per week"), "Yearly": t("Per year")}[freq]


def _add_panel(ctx: Ctx) -> None:
    """Add expenses: receipts and purchases, or regular costs (rent, payroll...) as monthly/weekly/yearly
    estimates."""
    T.card_header(t("Add expenses"), t("Snap or upload receipts, or describe what you bought"))
    purchases, regular = st.tabs([t("Receipts and purchases"), t("Regular costs")])
    with purchases:
        _capture_panel(ctx)
    with regular:
        _recurring_panel(ctx)


def _recurring_panel(ctx: Ctx) -> None:
    """A short form for a cost that repeats, like rent per month. It goes into the book as an estimate, spread
    over the days it covers like every recurring row."""
    st.caption(t("Rent, payroll, utilities and other costs that repeat. They're added as estimates: change them "
                 "in the expense book below once you have the bills."))
    first = ctx.tx_all["Day"].min().date() if ctx.has_tx else date.today().replace(day=1)
    can = session.can_edit()
    with st.form("exp_recurring", clear_on_submit=True, border=False):
        c1, c2, c3 = st.columns([1.2, 1, 1])
        cat = c1.selectbox(t("Category"), EXPENSE_CATEGORIES, key="rc_cat")
        amount = c2.number_input(t("Amount"), min_value=0.0, step=50.0, format="%.2f", value=None,
                                 placeholder="e.g. 3000", key="rc_amount")
        freq = c3.selectbox(t("How often"), list(PER_MONTH), format_func=_per, key="rc_freq")
        c4, c5 = st.columns(2)
        start = c4.date_input(t("Since"), value=first, key="rc_start", format="MM/DD/YYYY",
                              help=t("The first day this cost applies. Defaults to the first day of your sales data."))
        end = c5.date_input(t("Until (optional)"), value=None, key="rc_end", format="MM/DD/YYYY",
                            help=t("Leave empty if it's still going."))
        desc = st.text_input(t("Description"), placeholder="e.g. Storefront lease", key="rc_desc")
        add = st.form_submit_button(t("Add estimate"), icon=":material/add:", width="stretch", disabled=not can)
    if add:
        if not amount:
            st.warning(t("Enter an amount."), icon=":material/warning:")
        elif end is not None and start is not None and end < start:
            st.warning(t("The end date is before the start date."), icon=":material/warning:")
        else:
            row = {"Category": cat, "Description": desc.strip() or cat, "Vendor": "", "Amount": float(amount),
                   "Frequency": freq, "Start Date": start or first, "End Date": end, "Status": "Estimated",
                   "Receipt": None}
            _set_book(pd.concat([session.expense_book(), pd.DataFrame([row])], ignore_index=True))
            st.toast(f"Added {row['Description']}: {T.money(row['Amount'], 2)} {_per(freq).lower()} (estimated)",
                     icon=":material/check:")
            st.rerun()
    if not can:
        st.caption(t("Your role can't add expenses."))
    book = session.expense_book()
    rec = book[book["Frequency"].isin(list(PER_MONTH)) & book["Status"].eq("Estimated")] if not book.empty else book
    if not rec.empty:
        monthly = sum(float(a or 0) * PER_MONTH[f] for a, f in zip(rec["Amount"], rec["Frequency"]))
        st.caption(f"{len(rec)} estimated regular cost{'s' if len(rec) != 1 else ''} in the book, about "
                   f"{T.money(monthly)} a month in all.")


def _capture_panel(ctx: Ctx) -> None:
    st.session_state.setdefault("exp_chat", [])
    for role, msg in st.session_state.exp_chat[-4:]:
        cls = "bubble-q" if role == "user" else "bubble-a"
        align = "right" if role == "user" else "left"
        st.markdown(f'<div style="text-align:{align};margin:6px 0"><div class="{cls}" style="text-align:left">'
                    f'{T.esc(msg)}</div></div>', unsafe_allow_html=True)

    with st.form("exp_capture", clear_on_submit=True, border=False):
        text = st.text_area(t("Describe it"), height=90, label_visibility="collapsed",
                            placeholder="e.g. Yesterday: 3 bags of espresso beans at $14.50 from Counter Culture, "
                                        "and paper towels and dish soap at Target, $22 total.")
        files = st.file_uploader(t("Receipts"), type=["png", "jpg", "jpeg", "webp", "gif", "pdf"],
                                 accept_multiple_files=True, label_visibility="collapsed")
        go_ = st.form_submit_button(t("Read it"), width="stretch", icon=":material/auto_awesome:")
    # The camera widget asks the browser for the camera as soon as it's drawn, so draw it only after a click.
    if not st.session_state.get("exp_camera_on"):
        if st.button(t("Take a photo"), key="exp_camera_open", type="secondary", width="stretch",
                     icon=":material/photo_camera:"):
            st.session_state.exp_camera_on = True
            st.rerun()
    else:
        photo = st.camera_input(t("Receipt photo"), label_visibility="collapsed", key="exp_camera")
        if st.button(t("Close camera"), key="exp_camera_close", type="tertiary", icon=":material/close:"):
            st.session_state.exp_camera_on = False
            st.rerun()
        if photo is not None:
            st.session_state.exp_camera_on = False  # one photo per click; the camera turns off after reading
            files, text, go_ = [photo], "", True
    files = list(files or [])
    if go_ and (text.strip() or files):
        said = text.strip() or ", ".join(f.name for f in files)
        st.session_state.exp_chat.append(("user", said if not (text.strip() and files)
                                          else f"{text.strip()} (+{len(files)} receipt{'s' if len(files) > 1 else ''})"))
        with st.spinner(t("Reading…")):
            drafts, problems = _read(text, files)
        _queue().extend(drafts)
        n = len(drafts)
        msg = (f"Found {n} purchase{'s' if n != 1 else ''} to check on the right." if n else "I didn't find a purchase.")
        need = sum(int(d["lines"]["Unit price"].isna().sum()) for d in drafts)
        if need:
            msg += f" {need} item{'s' if need != 1 else ''} had no price shown."
        if files and not session.anthropic_ready():
            msg += " Add an Anthropic API key to have receipts read automatically."
        st.session_state.exp_chat += [("assistant", m) for m in [*problems, msg]]
        st.rerun()
    st.caption(t("Nothing reaches the books until you say yes."))


def _post(d: dict, estimated: bool) -> None:
    """Add a checked purchase to the books (keeping its receipt file when it can be stored)."""
    lines = d["lines"]
    _, gap, _ = draft_summary(lines, d["stated_total"])
    receipt_path = None
    if d.get("doc_bytes") and session.can_store_receipts():
        try:
            receipt_path = session.store_receipt(d["doc"], d["doc_bytes"], d.get("doc_type") or "")
        except Exception as e:  # noqa: BLE001
            st.session_state.exp_save_error = f"The expense was added, but its receipt wasn't stored: {e}"
    when = (d["date"] if pd.notna(d["date"]) else pd.Timestamp(date.today())).date()
    rows = svc.post_draft(lines, d["vendor"], when, "Document-backed" if d.get("doc") else "Confirmed", gap,
                          estimated=estimated, document=d.get("doc"), receipt_path=receipt_path)
    if rows:
        _set_book(pd.concat([session.expense_book(), pd.DataFrame(rows)], ignore_index=True))
        st.session_state.exp_chat.append(("assistant", f"Added {d['vendor'] or 'the purchase'}: {len(rows)} line"
                                                       f"{'s' if len(rows) != 1 else ''}, "
                                                       f"{T.money(sum(r['Amount'] for r in rows), 2)}."))


def _answer(d: dict, choice: str) -> None:
    """Yes / No / Change on the purchase at the front of the queue (a button callback)."""
    q = _queue()
    if choice == "change":
        d["editing"] = True
        return
    if choice in ("yes", "estimate"):
        _post(d, estimated=choice == "estimate")
    elif choice == "no":
        st.session_state.exp_chat.append(("assistant", f"Skipped {d['vendor'] or 'that purchase'}."))
    q.remove(d)


def _add_all() -> None:
    for d in list(_queue()):
        _answer(d, "yes")


def _ready(d: dict) -> bool:
    return not draft_summary(d["lines"], d["stated_total"])[2]


def _summary(d: dict) -> None:
    """The purchase as it would be booked: who, when, each line and the total."""
    lines = d["lines"].copy()
    lines["Total"] = lines["Qty"].astype(float) * pd.to_numeric(lines["Unit price"], errors="coerce")
    when = f"{fmt_date(d['date'], '%a %b %-d, %Y')}" if pd.notna(d["date"]) else t("today (no date shown)")
    doc = f' · <span class="card-sub">📎 {T.esc(d["doc"])}</span>' if d.get("doc") else ""
    st.markdown(f'<div style="font-size:1.05rem;font-weight:600">{T.esc(d["vendor"] or t("Unknown vendor"))}</div>'
                f'<div class="card-sub">{when}{doc}</div>', unsafe_allow_html=True)
    rows = "".join(
        f'<tr><td>{T.esc(str(r["Item"]))}</td><td style="text-align:right">{r["Qty"]:g}</td>'
        f'<td style="text-align:right">{T.money(r["Unit price"], 2) if pd.notna(r["Unit price"]) else "<b style=\'color:' + T.BAD + '\'>?</b>"}</td>'
        f'<td style="text-align:right">{T.money(r["Total"], 2) if pd.notna(r["Total"]) else "–"}</td>'
        f'<td class="card-sub">{T.esc(str(r["Category"]))}</td></tr>'
        for _, r in lines.iterrows() if str(r["Item"]).strip())
    st.markdown(f'<table class="exp-review"><thead><tr><th>Item</th><th>Qty</th><th>Each</th><th>Total</th>'
                f'<th>Category</th></tr></thead><tbody>{rows}</tbody></table>', unsafe_allow_html=True)
    priced, gap, issues = draft_summary(d["lines"], d["stated_total"])
    st.markdown(
        f'<div class="legend" style="font-size:.85rem;margin:8px 0">'
        f'<span>Items: <b>{T.money(priced, 2)}</b></span>'
        + (f'<span>Receipt total: <b>{T.money(d["stated_total"], 2)}</b></span>' if d["stated_total"] else "")
        + (f'<span style="color:{T.BAD}">Not itemized: <b>{T.money(gap, 2)}</b></span>' if gap else "")
        + "</div>", unsafe_allow_html=True)
    if issues:
        st.warning(" · ".join(issues) + ". " + t("Change it to fix, or add it as an estimate: it's marked Estimated "
                                                 "and anything not itemized goes in as one line."),
                   icon=":material/info:")


def _editor(d: dict) -> None:
    """Everything about the purchase, editable (the "Change" view)."""
    k = d["id"]
    c1, c2 = st.columns(2)
    d["vendor"] = c1.text_input(t("Vendor"), d["vendor"], key=f"dr_vendor_{k}")
    dt = d["date"] if pd.notna(d["date"]) else pd.Timestamp(date.today())
    d["date"] = pd.Timestamp(c2.date_input(t("Date"), dt.date(), key=f"dr_date_{k}"))
    d.setdefault("base", d["lines"])  # the editor's input stays fixed; its edits come back as d["lines"]
    d["lines"] = st.data_editor(d["base"], num_rows="dynamic", hide_index=True, width="stretch",
                                key=f"dr_lines_{k}_{d.get('v', 0)}", column_config={
                                    "Qty": st.column_config.NumberColumn(min_value=0.0, step=1.0, format="%g"),
                                    "Unit price": st.column_config.NumberColumn(format="$%.2f"),
                                    "Category": st.column_config.SelectboxColumn(options=EXPENSE_CATEGORIES),
                                    "Source": st.column_config.TextColumn(disabled=True)})
    stated = st.number_input(t("Receipt total"), value=float(d["stated_total"] or 0.0), min_value=0.0,
                             step=1.0, format="%.2f", key=f"dr_total_{k}")
    d["stated_total"] = stated or None


def _review_panel() -> None:
    q = _queue()
    T.card_header(t("Check before adding"),
                  (f"Purchase 1 of {len(q)}" if len(q) > 1 else t("Is this right?")) if q else t("Is this right?"))
    if not q:
        st.markdown('<p class="card-sub" style="padding:40px 0;text-align:center">Nothing to check. Describe a '
                    'purchase or add receipts on the left, and each one shows up here for a quick yes or no.</p>',
                    unsafe_allow_html=True)
        return
    d = q[0]
    can = session.can_edit()
    if d["editing"]:
        _editor(d)  # drawn first, so a change made just before clicking Done is already in `d`
        if st.button(t("Done"), key=f"dr_done_{d['id']}", width="stretch", icon=":material/check:"):
            d["editing"] = False
            d["base"], d["v"] = d["lines"], d.get("v", 0) + 1  # a later Change starts from these edits
            st.rerun()
        return
    _summary(d)
    ready = _ready(d)
    total = draft_summary(d["lines"], d["stated_total"])[0] + (draft_summary(d["lines"], d["stated_total"])[1] or 0)
    b1, b2, b3 = st.columns([1.4, 1, 1])
    b1.button(f"{t('Yes, add')} {T.money(total, 2)}" if ready else t("Add as estimate"), key=f"dr_yes_{d['id']}",
              type="primary", width="stretch", icon=":material/check:", disabled=not can,
              on_click=_answer, args=(d, "yes" if ready else "estimate"))
    b2.button(t("Change"), key=f"dr_change_{d['id']}", type="secondary", width="stretch", icon=":material/edit:",
              on_click=_answer, args=(d, "change"))
    b3.button(t("No"), key=f"dr_no_{d['id']}", type="secondary", width="stretch", icon=":material/close:",
              on_click=_answer, args=(d, "no"))
    if len(q) > 1 and all(_ready(x) for x in q):
        st.button(f"{t('Add all')} {len(q)}", key="dr_all", type="tertiary", disabled=not can, on_click=_add_all)
    if not can:
        st.caption(t("Your role can't add expenses."))


def render(ctx: Ctx) -> None:
    T.page_header(t("Expenses"), ctx.range_label())
    if ctx.has_tx or ctx.has_items:
        _days = (ctx.tx_all if ctx.has_tx else ctx.items_all)["Day"]
        controls.period_bar(_days.min().date(), _days.max().date(), rolling=False)
    left, right = st.columns([1, 1.25], gap="medium")
    with left, st.container(key="card_capture"):
        _add_panel(ctx)
    with right, st.container(key="card_draft"):
        _review_panel()

    exp = session.expense_book()
    alloc, total = svc.period_allocation(exp, ctx.start, ctx.end)
    counts = exp["Status"].value_counts() if not exp.empty else pd.Series(dtype=int)
    net = ctx.daily["Net Sales"].sum() if ctx.has_tx else 0
    T.tiles([
        T.tile(t("Expenses in period"), T.money(total)),
        T.tile(t("Share of net sales"), f"{total / net * 100:.0f}%" if net else "–"),
        T.tile(t("Estimated"), f"{counts.get('Estimated', 0)}", "rows to firm up" if counts.get("Estimated", 0) else None, False),
        T.tile(t("Confirmed"), f"{counts.get('Confirmed', 0)}"),
        T.tile(t("Document-backed"), f"{counts.get('Document-backed', 0)}"),
    ])
    st.markdown("")

    a, b = st.columns([1.6, 1], gap="medium")
    with a, st.container(key="card_book"):
        c1, c2 = st.columns([3, 2], vertical_alignment="center")
        with c1:
            T.card_header(t("Expense book"), t("Recurring costs spread evenly by day; one-time costs land on their date"))
        if st.session_state.get("exp_save_error"):
            st.error(st.session_state.pop("exp_save_error"), icon=":material/error:")
        if not session.can_edit():  # say why the buttons and the table are greyed out
            st.info(t("You can view the expenses but not change them. Ask an owner to turn on Edit expenses for you."),
                    icon=":material/lock:")
        with c2:
            s1, s2 = st.columns(2)
            if s1.button(t("Sample data"), type="secondary", width="stretch", disabled=not session.can_edit(),
                         help=t("Load placeholder cafe expenses, all marked Estimated")):
                _set_book(pd.concat([session.expense_book(), sample_book(ctx.tx_all["Day"].min().date()
                                                                         if ctx.has_tx else ctx.start)],
                                    ignore_index=True))
                st.rerun()
            if s2.button(t("Clear"), type="secondary", width="stretch", disabled=not session.can_edit()):
                _set_book(empty_book())
                st.rerun()
        # A Delete tick box per row (not part of the book) so single expenses can be removed
        view = exp.assign(Delete=False)[["Delete", *exp.columns]]
        edited = st.data_editor(view, num_rows="dynamic", width="stretch", hide_index=True, key="exp_editor",
                                disabled=not session.can_edit(),
                                column_config={
                                    "Delete": st.column_config.CheckboxColumn(
                                        t("Delete"), help=t("Tick expenses, then press Delete below"),
                                        default=False, width="small"),
                                    "Category": st.column_config.SelectboxColumn(options=EXPENSE_CATEGORIES, required=True),
                                    "Amount": st.column_config.NumberColumn(format="$%.2f", min_value=0.0, step=10.0),
                                    "Frequency": st.column_config.SelectboxColumn(options=FREQUENCIES, required=True),
                                    "Start Date": st.column_config.DateColumn("Start date"),
                                    "End Date": st.column_config.DateColumn("End date"),
                                    "Status": st.column_config.SelectboxColumn(options=STATUSES, required=True),
                                    "Receipt": st.column_config.TextColumn(
                                        disabled=True, help="Stored receipt file (open it below)"),
                                })
        marked = edited.pop("Delete").fillna(False).astype(bool)
        if marked.any():
            n = int(marked.sum())
            if st.button(f"{t('Delete')} {n} {t('expense') if n == 1 else t('expenses')}", key="exp_delete",
                         type="primary", icon=":material/delete:", disabled=not session.can_edit()):
                _set_book(edited[~marked].reset_index(drop=True))
                st.session_state.pop("exp_editor", None)  # start the table afresh from the saved book
                st.rerun()
        if not edited.equals(exp):
            _set_book(edited)
        stored = exp[exp["Receipt"].notna()] if session.can_store_receipts() else exp.iloc[0:0]
        if not stored.empty:
            r1, r2 = st.columns([3, 1], vertical_alignment="bottom")
            labels = {p: f"{desc} ({amt:,.2f})" for p, desc, amt in
                      zip(stored["Receipt"], stored["Description"], stored["Amount"])}
            pick = r1.selectbox(t("Receipts"), list(labels), format_func=labels.get, key="exp_receipt")
            try:
                r2.link_button(t("Open receipt"), session.receipt_url(pick), width="stretch")
            except Exception as e:  # noqa: BLE001
                r2.caption(f"Can't open it: {e}")
        d1, d2 = st.columns([1, 1])
        d1.download_button(t("Download expenses CSV"), to_csv_bytes(edited), "expenses.csv", "text/csv",
                           width="stretch")
        up = d2.file_uploader(t("Load expenses CSV"), type="csv", key="exp_up", label_visibility="collapsed",
                              disabled=not session.can_edit())
        # Keyed on the upload's id, not its name: a second file called expenses.csv (the download's name) must load too
        if up is not None and st.session_state.get("_exp_loaded") != up.file_id:
            try:
                _set_book(svc.book_from_csv(pd.read_csv(up)))
                st.session_state._exp_loaded = up.file_id
                st.session_state.pop("exp_editor", None)  # old table edits must not be replayed onto the new book
                st.rerun()
            except Exception as e:  # noqa: BLE001
                st.error(f"Could not load expenses: {e}")

    with b, st.container(key="card_expmix"):
        T.card_header(t("Where the money goes"), t("Allocated to the selected period"))
        if total > 0:
            s = alloc.sum().sort_values(ascending=False)
            s = s[s > 0]
            fig = go.Figure(go.Pie(labels=s.index, values=s.values, hole=0.6, sort=False,
                                   marker=dict(colors=T.SERIES, line=dict(color="#fff", width=3)), textinfo="none",
                                   hovertemplate="%{label}: %{value:$,.0f} (%{percent})<extra></extra>"))
            fig.add_annotation(text=f"<b>{T.money(total)}</b>", showarrow=False, font=dict(size=18))
            fig.update_layout(legend=dict(orientation="v", x=1.02, y=0.5, yanchor="middle", xanchor="left"),
                              margin=dict(l=0, r=0, t=4, b=4))
            T.chart(fig, 260, key="exp_pie")
            m = alloc.sum(axis=1).resample("MS").sum()
            st.markdown(T.progress_bars([(f"{i:%b %Y}", v / m.max(), T.money(v)) for i, v in m.tail(4).items()],
                                        colors=[T.INDIGO, T.LAVENDER]), unsafe_allow_html=True)
        else:
            st.markdown('<p class="card-sub" style="padding:30px 0;text-align:center">No expenses yet. Add one above, '
                        'type into the book, or load sample data.</p>', unsafe_allow_html=True)
