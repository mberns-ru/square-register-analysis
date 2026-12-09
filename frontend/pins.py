"""Pinned analyst answers: a chart or table from the AI Analyst, pinned to the Dashboard or to the page it belongs
to (Items, Refunds, Seasonality), shown there in a "Pinned" section until removed.

Kept for the session, per business (switching business shows that business's pins).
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


def _store() -> list[dict]:
    return st.session_state.setdefault("pins", {}).setdefault(session.business_id() or "local", [])


def pin(page: str, question: str, answer) -> None:
    """Pin an answer's chart and tables to `page` (a key of the app's pages, e.g. "Overview", "Items")."""
    _store().append({"id": uuid.uuid4().hex[:8], "page": page, "question": question, "text": answer.text,
                     "bars": list(answer.bars or []), "tables": [(title, df.copy()) for title, df in answer.tables],
                     "pinned": datetime.now().strftime("%b %-d, %H:%M")})


def is_pinned(page: str, question: str) -> bool:
    return any(p["page"] == page and p["question"] == question for p in _store())


def _unpin(pid: str) -> None:
    store = _store()
    store[:] = [p for p in store if p["id"] != pid]


def render(page: str) -> None:
    """The page's pinned answers, newest first (nothing when there are none)."""
    pins = [p for p in reversed(_store()) if p["page"] == page]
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
    out = df.copy()
    nums = out.select_dtypes("number").columns
    out[nums] = out[nums].round(2)
    return out
