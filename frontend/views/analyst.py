"""AI Analyst page: chat about the business's sales over a chosen period, see the data behind each answer, open
the page that charts it, and pin its chart or tables to the Dashboard or that page (frontend/pins.py). Other pages
show a small button that opens this page."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend import session
from frontend import theme as T
from frontend.i18n import t
from services.analyst.llm.router import engine_name
from services.analyst.routes import Route, routes
from services.analyst.service import HISTORY_TURNS, N_FUNCTIONS, Answer
from services.ingestion import Ctx
from services.metrics import REGISTRY, Metrics
from utils.dates import Period, fmt_date
from utils.export import to_csv_bytes
from utils.formatting import heading


MEMORY = HISTORY_TURNS // 2  # earlier exchanges sent with each new message, so follow-ups make sense


@st.cache_resource(show_spinner=False)
def _metrics(_tx: pd.DataFrame, _items: pd.DataFrame, key: tuple) -> Metrics:
    return Metrics(_tx, _items)


def ask_from_anywhere(question: str) -> None:
    """Ask a question on the Analyst page (used by suggestion buttons, and by buttons on other pages)."""
    st.session_state.pending_q = question
    page = st.session_state.get("_pages", {}).get("Analyst")
    if page is not None and st.session_state.get("_current_page") != "Analyst":
        st.switch_page(page)
    st.rerun()


def _for_display(df: pd.DataFrame) -> pd.DataFrame:
    """Rounded numbers, dates without a midnight time, and "Net sales" rather than "net_sales" as a header."""
    out = df.copy()
    nums = out.select_dtypes("number").columns
    out[nums] = out[nums].round(2)
    for c in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[c]) and (out[c].dropna().dt.normalize() == out[c].dropna()).all():
            out[c] = out[c].dt.date
    return out.rename(columns={c: heading(c) for c in out.columns})


def _numbers(a: Answer) -> None:
    """Every table behind a reply, in full, plus the metric calls and how the numbers were counted."""
    for title, df in a.tables:
        st.markdown(f"**{T.esc(title)}**")
        st.dataframe(_for_display(df), hide_index=True, width="stretch")
    trace = "<br>".join(T.esc(c) for c in a.calls) or "(no metric calls)"
    rng = f"Range: {T.esc(a.range_note)}<br>" if a.range_note else ""
    st.markdown(f'<div class="trace">{rng}Calculated with:<br>{trace}<br>Voided transactions excluded; '
                f'refunds netted against payments. Engine: {T.esc(engine_name(a.engine))}.</div>', unsafe_allow_html=True)


def _toggle_data(i: int) -> None:
    st.session_state.analyst_data_open ^= {i}


def _open_page(r: Route, dmin, dmax) -> None:
    """Show the page on the answer's dates: set its period, then switch once the script reruns."""
    start, end = max(r.start, dmin), min(r.end, dmax)
    st.session_state.period = "Custom"  # the page's period bar (frontend/controls.py)
    st.session_state.custom_range = (start, min(max(end, start), dmax))
    st.session_state.analyst_goto = r.page


def _csv(a: Answer) -> bytes:
    """Every table behind a reply, one after another (each under its title), as one CSV."""
    parts = []
    for title, df in a.tables:
        parts.append(f"{title}\n".encode() + to_csv_bytes(_for_display(df)))
    return b"\n".join(parts)


def _actions(a: Answer, i: int, dmin, dmax) -> None:
    """A row of small buttons at the end of a reply: pin, show the data, download it, open the page that charts it."""
    shown = i in st.session_state.analyst_data_open
    goto = routes(a.calls)
    if not (a.tables or a.calls or goto):
        return
    with st.container(horizontal=True, gap="small", key=f"answer_actions_{i}"):
        if a.tables or a.bars:
            _pin_menu(a, i, goto)
        st.button("", key=f"chat_data_{i}", type="secondary",
                  icon=":material/expand_less:" if shown else ":material/table:", on_click=_toggle_data, args=(i,),
                  help=t("Hide the data") if shown else t("See the data"))
        if a.tables:
            st.download_button("", _csv(a), f"analyst_answer_{i + 1}.csv", "text/csv", key=f"chat_dl_{i}",
                               icon=":material/download:", help=t("Download the data (CSV)"), type="secondary")
        for r in goto:
            st.button(t("Dashboard") if r.page == "Overview" else t(r.page), key=f"chat_go_{i}_{r.page}",
                      type="secondary", icon=":material/open_in_new:", on_click=_open_page, args=(r, dmin, dmax),
                      help=f"{t('Open')} · {fmt_date(r.start, '%b %-d, %Y')} – {fmt_date(r.end, '%b %-d, %Y')}")
    if shown:
        _numbers(a)


def _render_exchange(q: str, a: Answer, i: int, dmin, dmax) -> None:
    """One turn of the conversation: the owner's message on the right, the analyst's reply on the left, with a
    chart of its numbers and a row of small actions at the end."""
    from frontend import answer_charts
    st.markdown(f'<div class="chat-you"><span class="bubble-q">{T.esc(q)}</span></div>', unsafe_allow_html=True)
    with st.chat_message("assistant", avatar=":material/auto_awesome:"):
        st.markdown(a.text.replace("$", "\\$"))
        if a.bars:
            T.chart(answer_charts.bars_figure(a.bars), 220, key=f"ans_bars_{i}", bg=T.TINT)
        elif (fig := answer_charts.figure_for(a.tables)) is not None:
            T.chart(fig, answer_charts.chart_height(a.tables), key=f"ans_chart_{i}", bg=T.TINT)
        _actions(a, i, dmin, dmax)


def _guardrails() -> None:
    st.markdown(T.progress_bars([
        ("Approved metrics only", 1, f"{N_FUNCTIONS} functions"),
        ("Every answer traceable", 1, "calls + dates shown"),
        ("Scoped to this business", 1, "read-only"),
        ("Logged", 1, f"{len(st.session_state.analyst_log)} questions"),
    ], colors=[T.INDIGO, T.LAVENDER, T.ORANGE, T.PEACH]), unsafe_allow_html=True)
    llms = session.llm_options()
    st.caption(f"{llms[0][1]} answers, using only these functions for its numbers." if llms
               else "Built-in planner. Set ANTHROPIC_API_KEY or OPENAI_API_KEY to have an AI model plan the calls.")
    st.markdown(t("**Approved functions**"))
    for f in REGISTRY.values():
        st.markdown(f'<div style="margin:0 0 6px 0"><code style="color:{T.INDIGO};background:{T.TINT};'
                    f'border-radius:6px;padding:1px 6px;font-size:.75rem">{f.name}</code>'
                    f'<div class="card-sub" style="margin:2px 0 0 2px">{T.esc(f.description)}</div></div>',
                    unsafe_allow_html=True)


def _pin_menu(a: Answer, i: int, goto: list[Route]) -> None:
    """Pin this answer's chart and tables to the Dashboard or the page that charts it."""
    from frontend import pins
    q = st.session_state.analyst_log[i][1]
    available = st.session_state.get("_pages", {})
    targets = ["Overview"] + [r.page for r in goto if r.page != "Overview"]
    with st.popover("", icon=":material/push_pin:", help=t("Pin to a page")):
        for page in targets:
            if page not in available:
                continue
            label = t("Dashboard") if page == "Overview" else t(page)
            if pins.is_pinned(page, q):
                st.caption(f"✓ {t('Pinned to')} {label}")
            elif st.button(f"{t('Pin to')} {label}", key=f"pin_{i}_{page}", width="stretch"):
                pins.pin(page, q, a)
                st.rerun()
    pins.show_error()


def floating_button() -> None:
    """A small round button in the corner of every other page that opens the Analyst page."""
    page = st.session_state.get("_pages", {}).get("Analyst")
    if page is None:
        return
    with st.container(key="analyst_fab"):
        if st.button("", key="analyst_toggle", icon=":material/auto_awesome:", help=t("AI Analyst")):
            st.switch_page(page)


# What the analyst can work with (its approved metric functions cover these), with questions to start from
FOCUS = {
    "Sales": ["Net sales by month this year", "Why was {last} slower than {prev}?", "Compare {last} with {prev}"],
    "Items": ["Top 10 items in {last}", "Which items moved most between {prev} and {last}?",
              "Units by category in {last}"],
    "Refunds": ["Why were there refunds this year?", "Refunds by month this year", "Refunds by reason in {last}"],
    "Busy times": ["Average ticket by weekday in {last}", "Net sales by daypart in {last}",
                   "Best and worst days in the last 90 days"],
    "Unusual days": ["Flag unusual days in the last 90 days", "Were there unusual days in {last}?"],
}


def _focus_label(f: str) -> str:
    return {"Sales": t("Sales"), "Items": t("Items"), "Refunds": t("Refunds"), "Busy times": t("Busy times"),
            "Unusual days": t("Unusual days")}.get(f, f)


def _focus_note() -> list[dict]:
    """The chosen focus, as a note at the start of the conversation the AI model sees."""
    focus = st.session_state.get("analyst_focus") or []
    if not focus or len(focus) == len(FOCUS):
        return []
    return [{"role": "user", "content": f"For this conversation, focus on: {', '.join(focus).lower()}."},
            {"role": "assistant", "content": "Understood."}]


def render_page(ctx: Ctx) -> None:
    """The AI Analyst page, in focus mode: pick what to work with and the period, then chat across the page."""
    from frontend import controls
    if not ctx.has_tx:
        T.page_header(t("AI Analyst"), "")
        st.info(t("Upload transaction exports to ask the analyst."))
        return
    st.session_state.setdefault("analyst_log", [])
    st.session_state.setdefault("analyst_data_open", set())  # replies whose full data is showing
    st.session_state.setdefault("analyst_focus", list(FOCUS))
    goto = st.session_state.pop("analyst_goto", None)
    if goto in st.session_state.get("_pages", {}):  # an "Open <page>" button was pressed
        st.switch_page(st.session_state._pages[goto])
    log = st.session_state.analyst_log
    dmin, dmax = ctx.tx_all["Day"].min().date(), ctx.tx_all["Day"].max().date()
    m = _metrics(ctx.tx_all, ctx.items_all, (len(ctx.tx_all), len(ctx.items_all), str(ctx.tx_all["Day"].max())))

    # Focus bar: what to work with, the period, the model, and chat actions
    with st.container(key="analyst_focusbar"):
        st.markdown(f'<div class="focus-title"><span style="color:{T.INDIGO}">✦</span> {t("AI Analyst")}'
                    f'<span class="focus-sub">{t("Focus mode: pick what to work with, then ask")}</span></div>',
                    unsafe_allow_html=True)
        st.pills(t("Work with"), list(FOCUS), selection_mode="multi", key="analyst_focus",
                 format_func=_focus_label, help=t("Guides the AI model and the suggested questions"))
        controls.period_bar(dmin, dmax)
        c1, c2, c3, c4 = st.columns([2.2, 1, 1, 1], vertical_alignment="bottom")
        options = session.llm_options()
        if len(options) > 1:  # let people pick among the configured models that can run now
            labels = dict(options)
            c1.selectbox(t("Model"), list(labels), format_func=labels.get, key="analyst_model",
                         help=t("Which AI model plans the metric calls for your next question"))
        else:
            c1.caption(options[0][1] if options else t("Built-in planner (no AI key set)"))
        with c2.popover(t("Guardrails"), icon=":material/verified_user:", width="stretch"):
            _guardrails()
        if log:
            if c3.button(t("New chat"), key="analyst_clear", type="secondary", width="stretch",
                         icon=":material/add_comment:"):
                st.session_state.analyst_log = []
                st.session_state.analyst_data_open = set()
                st.rerun()
            c4.download_button(t("Log"), to_csv_bytes(pd.DataFrame([{"Asked": t_, "Question": qq,
                                                                     "Calls": len(a.calls)}
                                                                    for t_, qq, a in log])),
                               "analyst_log.csv", "text/csv", key="analyst_dl", width="stretch",
                               icon=":material/download:")
    st.caption(f"{t('Questions without dates use')} {ctx.range_label()}.")

    pending = st.session_state.pop("pending_q", None)  # from a suggestion or another page
    if pending:
        _answer(pending, m, ctx, dmin, dmax)

    last = pd.Timestamp(dmax).strftime("%B")
    prev = (pd.Timestamp(dmax) - pd.DateOffset(months=1)).strftime("%B")
    with st.container(key="analyst_focus_chat"):
        if not log:
            focus = st.session_state.analyst_focus or list(FOCUS)
            sugg = [q.format(last=last, prev=prev) for f in focus for q in FOCUS[f]][:8]
            st.markdown(f'<p class="card-title" style="margin:10px 0 8px 0">{t("Start with a question")}</p>',
                        unsafe_allow_html=True)
            cols = st.columns(2)
            for i, sug in enumerate(sugg):
                if cols[i % 2].button(sug, key=f"sug_{i}", type="secondary", width="stretch"):
                    ask_from_anywhere(sug)
        else:
            with st.container(key="analyst_thread"):
                for i, (_, q_, a_) in enumerate(log):
                    _render_exchange(q_, a_, i, dmin, dmax)
    q = st.chat_input("Ask a follow-up…" if log else f"Ask anything, e.g. why was {last} slow?", key="analyst_input")
    if q:
        _answer(q, m, ctx, dmin, dmax)
        st.rerun()


def _answer(q: str, m: Metrics, ctx: Ctx, dmin, dmax) -> None:
    log = st.session_state.analyst_log
    hist = _focus_note()
    for _, pq, pa in log[-MEMORY:]:
        hist += [{"role": "user", "content": pq}, {"role": "assistant", "content": pa.text}]
    with st.spinner("Thinking…"):
        try:
            ans = session.answer(q, m, Period(ctx.start, ctx.end, ctx.range_label()), dmin, dmax, ctx.window, hist,
                                 st.session_state.get("analyst_model"))
        except Exception as e:  # noqa: BLE001
            ans = Answer(f"I couldn't answer that with the approved metrics ({e}). Try naming a month, a metric "
                         f"(sales, transactions, tips, refunds) or a breakdown (by item, by daypart).")
    log.append((datetime.now().strftime("%Y-%m-%d %H:%M"), q, ans))
    session.log_question(q, ans)
