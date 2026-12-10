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

from datetime import timedelta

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
from frontend import controls, pins, session  # noqa: E402
from frontend.views import analyst, cumulative, data, expenses, forecast, items, legal, login, overview, refunds, reports, seasonality, settings  # noqa: E402,E501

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
_biz = session.current_business() if session.using_database() else None
logo, icon = T.logo_files(_biz["name"] if _biz else None)  # the business's name next to the mark
st.logo(logo, size="large", icon_image=icon)

pages = {
    "Overview": st.Page(lambda: overview.render(st.session_state._ctx), title=t("Dashboard"),
                        icon=":material/space_dashboard:", url_path="dashboard", default=True),
    "Analyst": st.Page(lambda: analyst.render_page(st.session_state._ctx), title=t("AI Analyst"),
                       icon=":material/auto_awesome:", url_path="analyst"),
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
    "Cumulative": st.Page(lambda: cumulative.render(st.session_state._ctx), title=t("Cumulative"),
                          icon=":material/stacked_line_chart:", url_path="cumulative"),
    "Data": st.Page(data.render, title=t("Data"), icon=":material/upload:", url_path="data"),
    "Settings": st.Page(settings.render, title=t("Settings"), icon=":material/settings:", url_path="settings"),
}
if not session.can_view_pnl():  # expenses and profit & loss are behind the "See profit & loss" switch
    for name in ("Expenses", "Reports", "Cumulative"):
        pages.pop(name, None)
if not session.can_use_analyst():
    pages.pop("Analyst", None)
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
    with st.sidebar:
        session.watch_for_new_data()  # newer uploads (yours or a teammate's) load in the background
else:  # local mode: files loaded on the Data page, else the data/ folder, kept in this session only
    tx_src, it_src = st.session_state.get("_local_sources") or ([], [])
    tx_src = tx_src or local_sources("transactions")
    it_src = it_src or local_sources("items")
    ds = session.load_dataset((signature(tx_src), signature(it_src)), tx_src, it_src)
if ds is None:  # still loading in the background: the app is already here, the pages fill in when it arrives
    if nav.url_path in ("settings", "privacy", "terms"):
        nav.run()
        st.stop()
    login.loading_data()
    st.stop()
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

# The period each page analyses: the Dashboard's is the DASHBOARD_PAST_DAYS before today, through today (its chart then
# carries on DASHBOARD_FUTURE_DAYS into the future, forecast); other pages pick it on the page
dashboard = nav.url_path in ("", "dashboard")
if dashboard and not tx_all.empty:
    end = controls.dashboard_anchor(max_d)  # today, or the latest data when that's more than a week old
    start, window = min(end, max(min_d, end - timedelta(days=controls.DASHBOARD_PAST_DAYS))), controls.DEFAULT_WINDOW
else:
    start, end, window = controls.resolve(min_d, max_d, fixed=dashboard)

st.session_state._ctx = make_ctx(ds, start, end, window)

_acct = session.current_account()
if _acct is not None and _acct.must_change_password:
    st.warning(t("You're signed in with a temporary password. Choose your own in Settings → Your account."),
               icon=":material/key:")
current = next((k for k, p in pages.items() if p.url_path == nav.url_path), "Overview")
st.session_state._current_page = current
if current != "Analyst":
    analyst.floating_button()  # the corner button that opens the AI Analyst page
nav.run()
pins.render(current)  # charts and tables pinned here from the AI Analyst
