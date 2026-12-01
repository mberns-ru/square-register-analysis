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
from services.ingestion import Ctx, local_sources, signature  # noqa: E402
from utils.dates import filter_range  # noqa: E402
from frontend import session  # noqa: E402
from frontend.views import analyst, expenses, forecast, items, legal, login, overview, refunds, reports, seasonality, settings  # noqa: E402,E501

import config  # noqa: E402
from utils.logging import configure as configure_logging  # noqa: E402

configure_logging(config.LOG_LEVEL)
settings.apply_query_params()  # ?theme=ocean etc. in the URL
T.inject()

# Public pages: readable without signing in.
LEGAL = {
    "privacy": st.Page(legal.render_privacy, title="Privacy Policy", icon=":material/shield:", url_path="privacy"),
    "terms": st.Page(legal.render_terms, title="Terms of Service", icon=":material/gavel:", url_path="terms"),
}

# ----------------------------------------------------------------------------
# Accounts (Supabase). Without SUPABASE_URL / SUPABASE_ANON_KEY the app runs in local mode.
# ----------------------------------------------------------------------------
if session.auth_enabled():
    if session.current_account() is None or not session.current_account().businesses:
        gate = (st.Page(login.render, title="Sign in", icon=":material/login:", url_path="signin", default=True)
                if session.current_account() is None else
                st.Page(login.render_first_business, title="Welcome", icon=":material/storefront:",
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
    "Overview": st.Page(lambda: overview.render(st.session_state._ctx), title="Overview", icon=":material/home:",
                        url_path="overview", default=True),
    "Items": st.Page(lambda: items.render(st.session_state._ctx), title="Items", icon=":material/coffee:",
                     url_path="items"),
    "Expenses": st.Page(lambda: expenses.render(st.session_state._ctx), title="Expenses",
                        icon=":material/receipt_long:", url_path="expenses"),
    "Refunds": st.Page(lambda: refunds.render(st.session_state._ctx), title="Refunds", icon=":material/undo:",
                       url_path="refunds"),
    "Forecast": st.Page(lambda: forecast.render(st.session_state._ctx), title="Forecast",
                        icon=":material/trending_up:", url_path="forecast"),
    "Seasonality": st.Page(lambda: seasonality.render(st.session_state._ctx), title="Seasonality",
                           icon=":material/calendar_month:", url_path="seasonality"),
    "Reports": st.Page(lambda: reports.render(st.session_state._ctx), title="Reports",
                       icon=":material/description:", url_path="reports"),
    "Settings": st.Page(settings.render, title="Settings", icon=":material/settings:", url_path="settings"),
}
st.session_state._pages = pages
st.session_state._legal_pages = {**LEGAL, "home": pages["Overview"]}
nav = st.navigation({"": list(pages.values()), "About": list(LEGAL.values())}, position="sidebar")
login.sidebar_account()
if not session.auth_enabled():
    st.sidebar.caption("Local mode: accounts are off. Add Supabase keys to turn on sign-in.")

with st.sidebar:
    with st.expander("Data", icon=":material/upload:"):
        can_upload = session.can_edit()
        tx_files = st.file_uploader("Transaction CSVs", type="csv", accept_multiple_files=True, key="tx",
                                    disabled=not can_upload)
        item_files = st.file_uploader("Item CSVs", type="csv", accept_multiple_files=True, key="items_up",
                                      disabled=not can_upload)
        if session.using_database():
            st.caption("Uploads are saved to your business. Re-uploading a month replaces it." if can_upload else
                       f"Your role ({session.current_business()['role']}) can see the data but not upload. "
                       "Ask an owner or manager.")
        else:
            st.caption("Select every file in the folder at once (Ctrl/Cmd+A). Re-uploading a month is safe: "
                       "duplicates are dropped.")
        upload_status = st.container()

uploaded_tx = [(f.name, f.getvalue()) for f in tx_files] if tx_files else []
uploaded_it = [(f.name, f.getvalue()) for f in item_files] if item_files else []
if session.using_database():  # signed in: the business's saved data (new uploads are saved first)
    ds = session.business_dataset(uploaded_tx, uploaded_it)
    with upload_status:
        login.upload_summary(st.session_state.get("upload_results"))
else:  # local mode: uploads, else the data/ folder, kept in this session only
    tx_src = uploaded_tx or local_sources("transactions")
    it_src = uploaded_it or local_sources("items")
    ds = session.load_dataset((signature(tx_src), signature(it_src)), tx_src, it_src)
tx_all, items_all, tx_rep, it_rep, daily_all = ds["tx"], ds["items"], ds["tx_report"], ds["items_report"], ds["daily"]

if nav.url_path in ("settings", "privacy", "terms"):  # work with or without data loaded
    nav.run()
    st.stop()

if tx_all.empty and items_all.empty:
    T.page_header("Welcome to Databased", "")
    with st.container(key="card_welcome"):
        T.card_header("Upload your Square exports to get started",
                      "Open the Data panel in the sidebar and select every CSV in your transactions and items folders.")
        st.markdown("Everything else — sales, rolling averages, refunds, forecasts and the AI analyst — "
                    "updates automatically from those files.")
    st.stop()

base = tx_all if not tx_all.empty else items_all
min_d, max_d = base["Day"].min().date(), base["Day"].max().date()

with st.sidebar:
    st.markdown('<div style="height:6px"></div>', unsafe_allow_html=True)
    presets = {"Last 30 days": 30, "Last 90 days": 90, "Last 12 months": 365, "All time": None, "Custom": -1}
    choice = st.selectbox("Period", list(presets), index=1, key="preset")
    if presets[choice] == -1:
        rng = st.date_input("Date range", value=(max(min_d, max_d - pd.Timedelta(days=89)), max_d),
                            min_value=min_d, max_value=max_d)
        start, end = (rng if isinstance(rng, tuple) and len(rng) == 2 else (min_d, max_d))
    elif presets[choice] is None:
        start, end = min_d, max_d
    else:
        start, end = max(min_d, max_d - pd.Timedelta(days=presets[choice] - 1)), max_d
    window = st.select_slider("Rolling average (days)", options=[3, 7, 14, 28, 30, 60, 90], value=7)
    st.caption(f"Data: {min_d:%b %-d, %Y} – {max_d:%b %-d, %Y}")

st.session_state._ctx = Ctx(
    tx_all=tx_all, items_all=items_all,
    tx=filter_range(tx_all, start, end), items=filter_range(items_all, start, end),
    daily_all=daily_all,
    daily=filter_range(daily_all, start, end).reindex(pd.date_range(start, end), fill_value=0)
    if not daily_all.empty else daily_all,
    start=start, end=end, window=window, tx_report=tx_rep, items_report=it_rep,
)

analyst.render_panel(st.session_state._ctx)  # full-width, collapsible, on every data page
nav.run()
