"""Everything the Streamlit app keeps per browser session, plus settings and caching.

services/ is framework-free; this module is the glue between it and Streamlit:
- settings: environment variables first, then .streamlit/secrets.toml
- the dataset cache (one parsed copy per distinct set of export files)
- accounts: one Supabase client per browser session, the signed-in Account and the selected business
- the expense book (kept in the session until it is saved to the database)
"""

from __future__ import annotations

import os

import pandas as pd
import streamlit as st

import config
from services import auth, ingestion
from services.analyst.llm.anthropic import AnthropicProvider
from services.analyst.llm.router import LLMRouter
from services.expenses import empty_book, normalize_book


# Settings -----------------------------------------------------------------------------------
def setting(name: str) -> str | None:
    v = os.environ.get(name)
    if v:
        return v
    try:
        return st.secrets.get(name)  # type: ignore[no-any-return]
    except Exception:  # noqa: BLE001  (no secrets file)
        return None


def anthropic_key() -> str | None:
    return setting("ANTHROPIC_API_KEY")


def anthropic_ready() -> bool:
    """Claude can be called directly (receipt reading): an API key is set and the package is installed."""
    return bool(anthropic_key()) and AnthropicProvider.installed()


def anthropic_model() -> str:
    """The Claude model for direct calls (receipt reading): ANTHROPIC_MODEL, else the default route's model."""
    provider, _, model = config.LLM_DEFAULT.partition(":")
    return setting("ANTHROPIC_MODEL") or (model if provider == "anthropic" else "claude-sonnet-5-5")


def llm_router() -> LLMRouter:
    """The analyst's LLM router: config.LLM_DEFAULT then config.LLM_FALLBACKS, over the API keys in settings."""
    default = config.LLM_DEFAULT
    if default.startswith("anthropic:") and setting("ANTHROPIC_MODEL"):
        default = f"anthropic:{setting('ANTHROPIC_MODEL')}"
    return LLMRouter({"anthropic": anthropic_key()}, default, config.LLM_FALLBACKS)


def supabase_config() -> tuple[str, str] | None:
    url = setting("SUPABASE_URL")
    key = setting("SUPABASE_ANON_KEY") or setting("SUPABASE_KEY")
    return (url, key) if url and key else None


def auth_enabled() -> bool:
    """Accounts are on when Supabase keys are configured; otherwise the app runs in local mode."""
    return supabase_config() is not None


# Data ---------------------------------------------------------------------------------------
@st.cache_resource(show_spinner="Reading exports…", max_entries=3)
def load_dataset(signature: tuple, _tx_sources: list, _item_sources: list) -> dict:
    """Loaded once per distinct set of files (signature) and shared, not copied, across reruns and sessions."""
    return ingestion.load_dataset(_tx_sources, _item_sources)


# Accounts -----------------------------------------------------------------------------------
_SESSION_KEYS = ("_sb", "account", "business_id", "auth_mode", "analyst_log")


def db():
    """This browser session's Supabase client (carries the signed-in user's token)."""
    if "_sb" not in st.session_state:
        url, key = supabase_config()  # type: ignore[misc]
        st.session_state._sb = auth.make_client(url, key)
    return st.session_state._sb


def current_account() -> auth.Account | None:
    return st.session_state.get("account")


def current_business() -> dict | None:
    """The business picked in the sidebar (or the first one); None when signed out or without a business."""
    acct = current_account()
    return acct.business(st.session_state.get("business_id")) if acct else None


def _start(acct: auth.Account) -> auth.Account:
    st.session_state.account = acct
    if acct.businesses and st.session_state.get("business_id") not in {b["business_id"] for b in acct.businesses}:
        st.session_state.business_id = acct.businesses[0]["business_id"]
    return acct


def sign_in(email: str, password: str) -> auth.Account:
    return _start(auth.sign_in(db(), email, password))


def sign_up(email: str, password: str, confirm: str, full_name: str, business_name: str) -> auth.Account | None:
    acct = auth.sign_up(db(), email, password, confirm, full_name, business_name)
    return _start(acct) if acct is not None else None


def send_reset_code(email: str) -> None:
    auth.send_reset_code(db(), email)


def reset_password(email: str, code: str, new_password: str, confirm: str) -> auth.Account:
    return _start(auth.reset_password(db(), email, code, new_password, confirm))


def create_business(name: str) -> None:
    acct = current_account()
    auth.create_business(db(), acct, name)
    _start(acct)


def sign_out() -> None:
    if "_sb" in st.session_state:
        auth.sign_out(st.session_state._sb)
    for k in _SESSION_KEYS:
        st.session_state.pop(k, None)


# Expenses -----------------------------------------------------------------------------------
def expense_book() -> pd.DataFrame:
    """This session's expense book (created empty on first use)."""
    if "expenses" not in st.session_state:
        st.session_state.expenses = empty_book()
    return normalize_book(st.session_state.expenses)
