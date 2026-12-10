"""Pinned analyst answers: a chart or table from the AI Analyst, pinned to the Dashboard or to the page it belongs
to (Items, Refunds, Seasonality), shown there in a "Pinned" section until removed.

Signed in, pins are saved with the business (core.pinned_insights), so they last and the whole team sees them;
the database decides who may pin and unpin. In local mode they are kept for the session.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend import session
from frontend import theme as T
from frontend.i18n import t
from models.repositories.pins import table_to_json
from services.pins import PinError


# Where pins live ----------------------------------------------------------------------------------------
def _local() -> list[dict]:
    return st.session_state.setdefault("pins", {}).setdefault("local", [])


def _saved() -> list[dict]:
    """The business's saved pins (loaded once per business, again after a change)."""
    bid = session.business_id()
    cached = st.session_state.get("_pins_db")
    if cached is None or cached[0] != bid:
        try:
            rows = session.backend().list_pins(bid)
        except PinError as e:
            st.session_state.pin_error = str(e)
            rows = []
        me = session.current_account().user_id
        manager = session.can_manage_team()
        cached = (bid, [{"id": r["pin_id"], "page": r["page"], "question": r["question"], "text": r["answer_text"],
                         "bars": r["bars"], "tables": r["tables"],
                         "pinned": pd.Timestamp(r["created_at"]).strftime("%b %-d, %Y"),
                         "removable": manager or str(r.get("created_by")) == str(me)} for r in rows])
        st.session_state._pins_db = cached
    return cached[1]


def _all() -> list[dict]:
    return _saved() if session.using_database() else _local()


def _reload() -> None:
    st.session_state.pop("_pins_db", None)


# Actions --------------------------------------------------------------------------------------------------
def pin(page: str, question: str, answer) -> None:
    """Pin an answer's chart and tables to `page` (a key of the app's pages, e.g. "Overview", "Items")."""
    if session.using_database():
        try:
            session.backend().add_pin(session.business_id(), page, question, answer.text, list(answer.bars or []),
                                      [table_to_json(title, df) for title, df in answer.tables])
        except PinError as e:
            st.session_state.pin_error = str(e)
        _reload()
        return
    _local().append({"id": uuid.uuid4().hex[:8], "page": page, "question": question, "text": answer.text,
                     "bars": list(answer.bars or []), "tables": [(title, df.copy()) for title, df in answer.tables],
                     "pinned": datetime.now().strftime("%b %-d, %H:%M"), "removable": True})


def is_pinned(page: str, question: str) -> bool:
    return any(p["page"] == page and p["question"] == question for p in _all())


def _unpin(pid: str) -> None:
    if session.using_database():
        try:
            session.backend().remove_pin(session.business_id(), pid)
        except PinError as e:
            st.session_state.pin_error = str(e)
        _reload()
        return
    store = _local()
    store[:] = [p for p in store if p["id"] != pid]


def show_error() -> None:
    """A pin that couldn't be saved or removed (shown once, on the next run)."""
    if err := st.session_state.pop("pin_error", None):
        st.error(err, icon=":material/push_pin:")


# Showing them ----------------------------------------------------------------------------------------------
def render(page: str) -> None:
    """The page's pinned answers, newest first (nothing when there are none)."""
    show_error()
    pins = [p for p in reversed(_all()) if p["page"] == page]
    if not pins:
        return
    st.markdown(f'<p class="card-title" style="margin:18px 0 6px 2px">📌 {t("Pinned from the AI Analyst")}</p>',
                unsafe_allow_html=True)
    cols = st.columns(2, gap="medium")
    for i, p in enumerate(pins):
        with cols[i % 2], st.container(key=f"card_pin_{p['id']}"):
            h1, h2 = st.columns([6, 1], vertical_alignment="top")
            h1.markdown(f'<p class="card-title">{T.esc(p["question"])}</p>'
                        f'<p class="card-sub">{t("Pinned")} {p["pinned"]}</p>', unsafe_allow_html=True)
            if p.get("removable", True):
                h2.button("", key=f"unpin_{p['id']}", icon=":material/close:", type="tertiary", help=t("Remove"),
                          on_click=_unpin, args=(p["id"],))
            if p["bars"]:
                fig = go.Figure(go.Bar(x=[k for k, _ in p["bars"]], y=[v for _, v in p["bars"]],
                                       marker=dict(color=[T.INDIGO if v >= 0 else T.ORANGE for _, v in p["bars"]],
                                                   cornerradius=5),
                                       text=[f"{v:+.1f}%" for _, v in p["bars"]], textposition="outside"))
                ymax = max(abs(v) for _, v in p["bars"]) * 1.3 or 1
                fig.update_yaxes(ticksuffix="%", range=[-ymax, ymax])
                T.chart(fig, 220, key=f"pin_chart_{p['id']}")
            for title, df in p["tables"][:2]:
                st.caption(title)
                st.dataframe(_rounded(df), hide_index=True, width="stretch", height=min(38 + 35 * len(df), 280))
            if not p["bars"] and not p["tables"]:
                st.markdown(p["text"].replace("$", "\\$"))


def _rounded(df: pd.DataFrame) -> pd.DataFrame:
    """Rounded numbers and headings as people read them."""
    from utils.formatting import heading
    out = df.copy()
    nums = out.select_dtypes("number").columns
    out[nums] = out[nums].round(2)
    return out.rename(columns={c: heading(c) for c in out.columns})
