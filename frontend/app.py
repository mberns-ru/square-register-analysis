"""
Databased — Square Register sales analytics dashboard (Streamlit)

Upload monthly Square exports (transactions + items), or drop them into data/transactions and data/items,
then explore sales, items, expenses, refunds, forecasts and seasonality, or ask the AI analyst.

Run:
    pip install -r requirements.txt
    streamlit run frontend/app.py

Optional: set ANTHROPIC_API_KEY (env var or .streamlit/secrets.toml) to let Claude plan the AI analyst's
metric calls and read receipts. Without it, a built-in rule-based planner is used.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

import sys
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # streamlit only puts frontend/ on the path; services/ etc. live at the repo root

st.set_page_config(page_title="Square Register Analysis", layout="wide", initial_sidebar_state="expanded",
                   page_icon=str(ROOT / "assets" / "favicon.png"))

from frontend import theme as T  # noqa: E402
from frontend import i18n  # noqa: E402
from frontend.i18n import t  # noqa: E402
from services.ingestion import local_sources, make_ctx, signature  # noqa: E402
from frontend import session  # noqa: E402
from frontend.views import analyst, data, expenses, forecast, items, legal, login, overview, refunds, reports, seasonality, settings  # noqa: E402,E501

import config  # noqa: E402
from utils.logging import configure as configure_logging  # noqa: E402
from utils.dates import fmt_date  # noqa: E402

configure_logging(config.get_settings().log_level)
settings.apply_query_params()  # ?theme=ocean etc. in the URL
i18n.apply_query_param()  # ?lang=<code>, e.g. ?lang=es
T.inject()

# Public pages: readable without signing in.
LEGAL = {
    "privacy": st.Page(legal.render_privacy, title=t("Privacy Policy"), icon=":material/shield:", url_path="privacy"),
    "terms": st.Page(legal.render_terms, title=t("Terms of Service"), icon=":material/gavel:", url_path="terms"),
}

# ----------------------------------------------------------------------------
# Accounts (Supabase). Without SUPABASE_URL / SUPABASE_ANON_KEY the app runs in local mode.
# ----------------------------------------------------------------------------
if session.auth_enabled():
    if session.current_account() is None or not session.current_account().businesses:
        gate = (st.Page(login.render, title=t("Sign in"), icon=":material/login:", url_path="signin", default=True)
                if session.current_account() is None else
                st.Page(login.render_first_business, title=t("Welcome"), icon=":material/storefront:",
                        url_path="welcome", default=True))
        st.session_state._legal_pages = {**LEGAL, "home": gate}
        st.navigation([gate, *LEGAL.values()], position="hidden").run()
        st.stop()

# ----------------------------------------------------------------------------
# Data sources: uploads win; otherwise read the local data/ folder if present
# ----------------------------------------------------------------------------
logo, icon = T.logo_files()
st.logo(logo, size="large", icon_image=icon)

pages = {
    "Overview": st.Page(lambda: overview.render(st.session_state._ctx), title=t("Overview"), icon=":material/home:",
                        url_path="overview", default=True),
    "Items": st.Page(lambda: items.render(st.session_state._ctx), title=t("Items"), icon=":material/coffee:",
                     url_path="items"),
    "Expenses": st.Page(lambda: expenses.render(st.session_state._ctx), title=t("Expenses"),
                        icon=":material/receipt_long:", url_path="expenses"),
    "Refunds": st.Page(lambda: refunds.render(st.session_state._ctx), title=t("Refunds"), icon=":material/undo:",
                       url_path="refunds"),
    "Forecast": st.Page(lambda: forecast.render(st.session_state._ctx), title=t("Forecast"),
                        icon=":material/trending_up:", url_path="forecast"),
    "Seasonality": st.Page(lambda: seasonality.render(st.session_state._ctx), title=t("Seasonality"),
                           icon=":material/calendar_month:", url_path="seasonality"),
    "Reports": st.Page(lambda: reports.render(st.session_state._ctx), title=t("Reports"),
                       icon=":material/description:", url_path="reports"),
    "Data": st.Page(data.render, title=t("Data"), icon=":material/upload:", url_path="data"),
    "Settings": st.Page(settings.render, title=t("Settings"), icon=":material/settings:", url_path="settings"),
}
if not session.can_view_pnl():  # expenses and profit & loss are behind the "See profit & loss" switch
    for name in ("Expenses", "Reports"):
        pages.pop(name, None)
st.session_state._pages = pages
st.session_state._legal_pages = {**LEGAL, "home": pages["Overview"]}
nav = st.navigation({"": list(pages.values()), "About": list(LEGAL.values())}, position="sidebar")
login.sidebar_account()
if not session.auth_enabled():
    st.sidebar.caption(t("Local mode: accounts are off. Add Supabase keys to turn on sign-in."))

if session.using_database():  # signed in: the business's saved data (the Data page starts saves in the background)
    ds = session.business_dataset([], [])
    if nav.url_path != "data":  # a save keeps going while you use other pages; its progress shows in the sidebar
        with st.sidebar:
            login.upload_progress()
else:  # local mode: files loaded on the Data page, else the data/ folder, kept in this session only
    tx_src, it_src = st.session_state.get("_local_sources") or ([], [])
    tx_src = tx_src or local_sources("transactions")
    it_src = it_src or local_sources("items")
    ds = session.load_dataset((signature(tx_src), signature(it_src)), tx_src, it_src)
tx_all, items_all = ds["tx"], ds["items"]
st.session_state._ds = ds  # the Data page shows what's loaded

if nav.url_path in ("data", "settings", "privacy", "terms"):  # work with or without data loaded
    nav.run()
    st.stop()

if tx_all.empty and items_all.empty:
    T.page_header(t("Welcome to Databased"), "")
    with st.container(key="card_welcome"):
        T.card_header(t("Upload your Square exports to get started"),
                      t("Open the Data page and select every CSV in your transactions and items folders."))
        st.markdown(t("Everything else — sales, rolling averages, refunds, forecasts and the AI analyst — "
                    "updates automatically from those files."))
        st.page_link(pages["Data"], label=t("Go to the Data page"), icon=":material/upload:")
    st.stop()

base = tx_all if not tx_all.empty else items_all
min_d, max_d = base["Day"].min().date(), base["Day"].max().date()

with st.sidebar:
    st.markdown('<div style="height:6px"></div>', unsafe_allow_html=True)
    presets = {"Last 30 days": 30, "Last 90 days": 90, "Last 12 months": 365, "All time": None, "Custom": -1}
    choice = st.selectbox(t("Period"), list(presets), index=1, key="preset")
    if presets[choice] == -1:
        # keyed so the analyst's "Open <page>" buttons can set it (frontend/views/analyst.py)
        st.session_state.setdefault("custom_range", (max(min_d, max_d - pd.Timedelta(days=89)), max_d))
        rng = st.date_input(t("Date range"), min_value=min_d, max_value=max_d, key="custom_range")
        start, end = (rng if isinstance(rng, tuple) and len(rng) == 2 else (min_d, max_d))
    elif presets[choice] is None:
        start, end = min_d, max_d
    else:
        start, end = max(min_d, max_d - pd.Timedelta(days=presets[choice] - 1)), max_d
    window = st.select_slider(t("Rolling average (days)"), options=[3, 7, 14, 28, 30, 60, 90], value=7)
    st.caption(f"Data: {fmt_date(min_d, '%b %-d, %Y')} – {fmt_date(max_d, '%b %-d, %Y')}")

st.session_state._ctx = make_ctx(ds, start, end, window)

_acct = session.current_account()
if _acct is not None and _acct.must_change_password:
    st.warning(t("You're signed in with a temporary password. Choose your own in Settings → Your account."),
               icon=":material/key:")
if session.can_use_analyst():
    analyst.render_panel(st.session_state._ctx)  # full-width, collapsible, on every data page
nav.run()
