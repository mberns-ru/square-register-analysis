"""The period (and rolling-average window) a page analyses, picked on the page itself, not in the sidebar.

The Dashboard always shows 90 days centred on today: the past DASHBOARD_PAST_DAYS (days after the latest upload are
forecast) and today plus the next DASHBOARD_FUTURE_DAYS, forecast. Pages that analyse a period (Items, Refunds, Seasonality, Expenses,
Reports) show a compact bar under their title; the choice is kept for the session, so moving between those pages
keeps the same dates. The analyst's "Open <page>" buttons set it too (frontend/views/analyst.py).
"""

from __future__ import annotations

from datetime import date, timedelta

import streamlit as st

from frontend.i18n import t

PRESETS = {"Last 30 days": 30, "Last 90 days": 90, "Last 12 months": 365, "All time": None, "Custom": -1}
DEFAULT = "Last 90 days"
WINDOWS = [3, 7, 14, 28, 30, 60, 90]
DEFAULT_WINDOW = 7
DASHBOARD_PAST_DAYS = 45    # the Dashboard's chart: this many days before today (gray)...
DASHBOARD_FUTURE_DAYS = 45  # ...then today and the days after it, forecast (orange)
DASHBOARD_FRESH_DAYS = 7    # data older than this: the Dashboard shows the days up to the latest data instead


def today() -> date:
    """Today in the viewer's time zone (the browser's), else the server's."""
    try:
        import pandas as pd
        tz = st.context.timezone
        if tz:
            return pd.Timestamp.now(tz=tz).date()
    except Exception:  # noqa: BLE001 - no browser context (tests, bare mode)
        pass
    return date.today()


def dashboard_anchor(max_d: date) -> date:
    """The day the Dashboard is centred on: today while the data is recent (the few days since the latest upload are
    forecast), else the latest day with data, so the Dashboard shows real sales rather than months of forecast."""
    now = today()
    return now if (now - max_d).days <= DASHBOARD_FRESH_DAYS else max_d


def resolve(min_d: date, max_d: date, fixed: bool = False) -> tuple[date, date, int]:
    """(start, end, window) for this run: the session's choice, or the last 90 days and a 7-day average when
    `fixed` (the Dashboard)."""
    last_90 = (max(min_d, max_d - timedelta(days=89)), max_d)
    if fixed:
        return (*last_90, DEFAULT_WINDOW)
    choice = st.session_state.get("period", DEFAULT)
    days = PRESETS.get(choice, 90)
    window = st.session_state.get("avg_window", DEFAULT_WINDOW)
    if days == -1:
        rng = st.session_state.get("custom_range") or last_90
        start, end = (rng if isinstance(rng, (tuple, list)) and len(rng) == 2 else last_90)
        start, end = max(min_d, min(start, max_d)), min(max_d, max(end, min_d))
        return (start, end, window) if start <= end else (*last_90, window)
    if days is None:
        return min_d, max_d, window
    return max(min_d, max_d - timedelta(days=days - 1)), max_d, window


def _keep(src: str, dst: str) -> None:
    st.session_state[dst] = st.session_state[src]


def period_bar(min_d: date, max_d: date, rolling: bool = False) -> None:
    """Period picker (and, with `rolling`, the rolling-average window) for the page it's on."""
    choice = st.session_state.get("period", DEFAULT)
    names = list(PRESETS)
    cols = st.columns([1.4, 1.8, 1.6, 2.2] if rolling else [1.4, 1.8, 3.8], vertical_alignment="bottom")
    cols[0].selectbox(t("Period"), names, index=names.index(choice) if choice in names else 1, key="_w_period",
                      on_change=_keep, args=("_w_period", "period"))
    if choice == "Custom":
        cur = st.session_state.get("custom_range") or (max(min_d, max_d - timedelta(days=89)), max_d)
        cols[1].date_input(t("Date range"), value=tuple(cur), min_value=min_d, max_value=max_d, key="_w_range",
                           on_change=_keep, args=("_w_range", "custom_range"))
    if rolling:
        cols[2].select_slider(t("Rolling average (days)"), options=WINDOWS,
                              value=st.session_state.get("avg_window", DEFAULT_WINDOW), key="_w_window",
                              on_change=_keep, args=("_w_window", "avg_window"))
