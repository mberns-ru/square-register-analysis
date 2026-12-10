"""AI Analyst page: chat about the business's sales over a chosen period, see the data behind each answer, open
the page that charts it, and pin its chart or tables to the Dashboard or that page (frontend/pins.py). Other pages
show a small button that opens the analyst in a small window over the page; both share one chat history."""

from __future__ import annotations

import re
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend import session
from frontend import theme as T
from frontend.i18n import t
from services.analyst.llm.router import engine_name
from services.analyst.routes import Route, routes
from services.analyst.service import HISTORY_TURNS, Answer
from services.ingestion import Ctx
from services.metrics import Metrics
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


def _numbers(a: Answer, i: int | None = None) -> None:
    """Every table behind a reply, in full, and (folded away) how the numbers were calculated."""
    for title, df in a.tables:
        if len(a.tables) > 1:
            st.markdown(f'<p class="card-sub" style="margin:4px 0 2px 0 !important">{T.esc(title)}</p>',
                        unsafe_allow_html=True)
        st.dataframe(_for_display(df), hide_index=True, width="stretch", height=min(38 + 35 * len(df), 320))
    code = [c.split("\n", 1) for c in a.calls if "\n" in c]  # run_python: a title line, then the code it ran
    trace = "<br>".join(T.esc(c.split("\n", 1)[0]) for c in a.calls) or "(no metric calls)"
    rng = f"Range: {T.esc(a.range_note)}<br>" if a.range_note else ""
    with st.expander(t("How this was calculated"), icon=":material/functions:"):
        st.markdown(f'<div class="trace" style="border:none;margin:0;padding:0">{rng}Calculated with:<br>{trace}<br>'
                    f'Voided transactions excluded; refunds netted against payments. '
                    f'Engine: {T.esc(engine_name(a.engine))}.</div>', unsafe_allow_html=True)
        for title, src in code:
            st.caption(title)
            st.code(src, language="python")


VIZ_WORDS = re.compile(r"\b(chart|graph|plot|visual|visuali[sz]e|trend|over time|draw|show me)", re.I)


def wants_chart(question: str) -> bool:
    """Is this a question for a picture (chart, graph, plot, trend) rather than for numbers?"""
    return bool(VIZ_WORDS.search(question))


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
    """A row of small buttons at the end of a reply: pin, download the data, open the page that charts it."""
    goto = routes(a.calls)
    if not (a.tables or a.bars or goto):
        return
    with st.container(horizontal=True, gap="small", key=f"answer_actions_{i}"):
        if a.tables or a.bars:
            _pin_menu(a, i, goto)
        if a.tables:
            st.download_button("", _csv(a), f"analyst_answer_{i + 1}.csv", "text/csv", key=f"chat_dl_{i}",
                               icon=":material/download:", help=t("Download the data (CSV)"), type="secondary")
        for r in goto:
            st.button(t("Dashboard") if r.page == "Overview" else t(r.page), key=f"chat_go_{i}_{r.page}",
                      type="secondary", icon=":material/open_in_new:", on_click=_open_page, args=(r, dmin, dmax),
                      help=f"{t('Open')} · {fmt_date(r.start, '%b %-d, %Y')} – {fmt_date(r.end, '%b %-d, %Y')}")


def _render_exchange(q: str, a: Answer, i: int, dmin, dmax, mini: bool = False) -> None:
    """One turn of the conversation: the question on the right; the reply on the left with what it found. A
    question for a picture opens on the chart, with the data a tab away; a question for numbers opens on the
    table, with the chart a tab away."""
    from frontend import answer_charts
    st.markdown(f'<div class="chat-you"><span class="bubble-q">{T.esc(q)}</span></div>', unsafe_allow_html=True)
    with st.chat_message("assistant", avatar=":material/auto_awesome:"):
        st.markdown(a.text.replace("$", "\\$"))
        if mini:  # the small window: the reply and its chart; tables, pins and links are on the full page
            fig = answer_charts.bars_figure(a.bars) if a.bars else answer_charts.figure_for(a.tables)
            if fig is not None:
                T.chart(fig, 200, key=f"mini_chart_{i}", bg=T.TINT)
            return
        fig = (answer_charts.bars_figure(a.bars) if a.bars else answer_charts.figure_for(a.tables))
        height = 220 if a.bars else answer_charts.chart_height(a.tables)

        def chart():
            T.chart(fig, height, key=f"ans_chart_{i}", bg=T.TINT)

        if fig is not None and a.tables:
            first, second = (t("Chart"), t("Data")) if wants_chart(q) else (t("Table"), t("Chart"))
            tab1, tab2 = st.tabs([first, second])
            with tab1:
                chart() if first == t("Chart") else _numbers(a, i)
            with tab2:
                chart() if second == t("Chart") else _numbers(a, i)
        elif fig is not None:
            chart()
        elif a.tables:
            _numbers(a, i)
        _actions(a, i, dmin, dmax)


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
    """A small round button in the corner of every other page that opens the analyst in a small window over the
    page (the same conversation as the Analyst page)."""
    page = st.session_state.get("_pages", {}).get("Analyst")
    if page is None:
        return
    with st.container(key="analyst_fab"):
        if st.button("", key="analyst_toggle", icon=":material/auto_awesome:", help=t("AI Analyst")):
            st.session_state.mini_open = True
    if st.session_state.get("mini_open"):  # stays open across reruns of the page until it is closed
        st.dialog(t("AI Analyst"), width="medium", on_dismiss=_close_mini)(_mini_window)()


def _close_mini() -> None:
    st.session_state.mini_open = False


def _default_period(dmin, dmax) -> tuple[Period, int]:
    """The period the Analyst page is set to (questions without dates use it), and its rolling window."""
    from frontend import controls
    from utils.dates import range_label
    start, end, window = controls.resolve(dmin, dmax)
    return Period(start, end, range_label(start, end)), window


def _mini_window() -> None:
    """The analyst in a small window: the conversation so far, a box to ask, and a link to the full page. Runs as
    its own fragment, so asking doesn't close it or rerun the page underneath."""
    ctx = st.session_state.get("_ctx")
    if ctx is None or ctx.tx_all.empty:
        st.info(t("Upload transaction exports to ask the analyst."))
        return
    log = st.session_state.setdefault("analyst_log", [])
    st.session_state.setdefault("analyst_focus", list(FOCUS))
    dmin, dmax = ctx.tx_all["Day"].min().date(), ctx.tx_all["Day"].max().date()
    m = _metrics(ctx.tx_all, ctx.items_all, (len(ctx.tx_all), len(ctx.items_all), str(ctx.tx_all["Day"].max())))
    period, window = _default_period(dmin, dmax)
    last = pd.Timestamp(dmax).strftime("%B")
    prev = (pd.Timestamp(dmax) - pd.DateOffset(months=1)).strftime("%B")

    asked = None
    with st.container(key="mini_thread", height=420):
        if not log:
            st.caption(f"{t('Questions without dates use')} {period.label}.")
            for i, sug in enumerate([q.format(last=last, prev=prev) for q in FOCUS["Sales"]]):
                if st.button(sug, key=f"mini_sug_{i}", type="secondary", width="stretch"):
                    asked = sug
        for i, (_, q_, a_) in enumerate(log):
            _render_exchange(q_, a_, i, dmin, dmax, mini=True)
    q = st.chat_input("Ask a follow-up…" if log else f"Ask anything, e.g. why was {last} slow?",
                      key="analyst_mini_input") or asked
    with st.container(horizontal=True, gap="small", key="mini_actions"):
        if st.button(t("Open the AI Analyst page"), key="analyst_open_page", icon=":material/open_in_full:",
                     type="secondary"):
            st.session_state.mini_open = False
            st.switch_page(st.session_state._pages["Analyst"])
        if log and st.button("", key="mini_clear", type="secondary", icon=":material/add_comment:", help=t("New chat")):
            st.session_state.analyst_log = []
            st.rerun()
    if q:
        _answer(q, m, period, window, dmin, dmax)
        st.rerun()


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
    st.session_state.setdefault("analyst_focus", list(FOCUS))
    goto = st.session_state.pop("analyst_goto", None)
    if goto in st.session_state.get("_pages", {}):  # an "Open <page>" button was pressed
        st.switch_page(st.session_state._pages[goto])
    log = st.session_state.analyst_log
    dmin, dmax = ctx.tx_all["Day"].min().date(), ctx.tx_all["Day"].max().date()
    m = _metrics(ctx.tx_all, ctx.items_all, (len(ctx.tx_all), len(ctx.items_all), str(ctx.tx_all["Day"].max())))

    # A slim bar: what the analyst is set to, with the settings folded away until needed
    options = session.llm_options()
    labels = dict(options)
    model = labels.get(st.session_state.get("analyst_model")) or (options[0][1] if options else None)
    focus = st.session_state.analyst_focus or list(FOCUS)
    focus_txt = t("Everything") if len(focus) == len(FOCUS) else ", ".join(_focus_label(f) for f in focus)
    with st.container(key="analyst_bar", horizontal=True, vertical_alignment="center", gap="small"):
        st.markdown(f'<div class="ab-head"><div class="ab-title"><span style="color:{T.INDIGO}">✦</span> '
                    f'{t("AI Analyst")}</div><div class="ab-sum">{T.esc(focus_txt)} · {T.esc(ctx.range_label())}'
                    + (f" · {T.esc(model)}" if model else "") + "</div></div>",
                    unsafe_allow_html=True)
        if log:
            if st.button("", key="analyst_clear", type="secondary", icon=":material/add_comment:",
                         help=t("New chat")):
                st.session_state.analyst_log = []
                st.rerun()
            st.download_button("", to_csv_bytes(pd.DataFrame([{"Asked": t_, "Question": qq, "Calls": len(a.calls)}
                                                              for t_, qq, a in log])),
                               "analyst_log.csv", "text/csv", key="analyst_dl", icon=":material/download:",
                               help=t("Download the chat log"), type="secondary")
    with st.expander(t("Change focus, period or model"), icon=":material/tune:"):
        st.pills(t("Work with"), list(FOCUS), selection_mode="multi", key="analyst_focus",
                 format_func=_focus_label, help=t("Guides the AI model and the suggested questions"))
        controls.period_bar(dmin, dmax)
        if len(options) > 1:  # let people pick among the configured models that can run now
            st.selectbox(t("Model"), list(labels), format_func=labels.get, key="analyst_model",
                         help=t("Which AI model plans the metric calls for your next question"))
        st.caption(f"{t('Questions without dates use')} {ctx.range_label()}. "
                   + t("The analyst only uses approved calculations on this business's data, shows how each "
                       "number was worked out, and logs every question."))

    pending = st.session_state.pop("pending_q", None)  # from a suggestion or another page
    if pending:
        _answer(pending, m, Period(ctx.start, ctx.end, ctx.range_label()), ctx.window, dmin, dmax)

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
        _answer(q, m, Period(ctx.start, ctx.end, ctx.range_label()), ctx.window, dmin, dmax)
        st.rerun()


def _answer(q: str, m: Metrics, period: Period, window: int, dmin, dmax) -> None:
    log = st.session_state.analyst_log
    hist = _focus_note()
    for _, pq, pa in log[-MEMORY:]:
        hist += [{"role": "user", "content": pq}, {"role": "assistant", "content": pa.text}]
    with st.spinner("Thinking…"):
        try:
            ans = session.answer(q, m, period, dmin, dmax, window, hist,
                                 st.session_state.get("analyst_model"))
        except Exception as e:  # noqa: BLE001
            ans = Answer(f"I couldn't answer that with the approved metrics ({e}). Try naming a month, a metric "
                         f"(sales, transactions, tips, refunds) or a breakdown (by item, by daypart).")
    log.append((datetime.now().strftime("%Y-%m-%d %H:%M"), q, ans))
    session.log_question(q, ans)
