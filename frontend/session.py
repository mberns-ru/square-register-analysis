"""Everything the Streamlit app keeps per browser session, plus settings and caching.

When accounts are on and a business is selected, data lives in the database: uploads are saved there, the
business's saved data is what the pages show, the expense book is loaded from and saved to it, and analyst
questions are logged. In local mode (no Supabase keys) everything stays in this session, from CSVs.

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
from services import auth, dataset, ingestion
from services import expenses as expense_svc
from services.analyst.llm.anthropic import AnthropicProvider
from services.analyst.llm.router import LLMRouter
from services.expenses import empty_book, normalize_book
from utils.logging import get_logger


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
# Cleared on sign-out, so the next person using this browser starts clean (incl. cached business data).
_SESSION_KEYS = ("_sb", "account", "business_id", "auth_mode", "analyst_log", "_db_ds", "_saved_sig",
                 "upload_results", "_exp_bid", "expenses", "draft", "exp_chat")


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


# Business data in the database ------------------------------------------------------------------
def business_id() -> str | None:
    """The selected business when signed in with accounts on; None in local mode."""
    if not auth_enabled():
        return None
    b = current_business()
    return b["business_id"] if b else None


def using_database() -> bool:
    return business_id() is not None


def can_edit() -> bool:
    """Owners and managers can upload and edit; viewers only read. Always true in local mode."""
    if not using_database():
        return True
    return current_business()["role"] in ("owner", "manager")


def is_admin() -> bool:
    acct = current_account()
    return bool(acct and acct.is_admin)


def can_manage_team() -> bool:
    """Owners of the selected business, and app admins."""
    b = current_business()
    return using_database() and (b["role"] == "owner" or is_admin())


def refresh_account() -> None:
    """Reload the signed-in account's memberships and app role (after team changes)."""
    acct = current_account()
    if acct is not None:
        auth.refresh_businesses(db(), acct)
        _start(acct)


def business_dataset(tx_sources: list, item_sources: list) -> dict:
    """Save any newly uploaded files (once per set of files), then return the business's saved data, cached for
    this session until the next save or a change of business."""
    bid = business_id()
    if tx_sources or item_sources:
        sig = (bid, ingestion.signature(tx_sources), ingestion.signature(item_sources))
        if st.session_state.get("_saved_sig") != sig:
            with st.spinner("Saving your exports…"):
                st.session_state.upload_results = dataset.save_uploads(db(), bid, tx_sources, item_sources)
            st.session_state._saved_sig = sig
            st.session_state.pop("_db_ds", None)
    cached = st.session_state.get("_db_ds")
    if cached is None or cached[0] != bid:
        with st.spinner("Loading your data…"):
            cached = (bid, dataset.load_business_dataset(db(), bid))
        st.session_state._db_ds = cached
    return cached[1]


def log_question(question: str, answer) -> None:
    """Record an analyst question for the business (signed in only). Never interrupts the answer."""
    if not using_database():
        return
    from services.analyst.service import log_question as log
    try:
        log(db(), business_id(), question, answer)
    except Exception as e:  # noqa: BLE001
        get_logger(__name__).warning("couldn't log analyst question: %s", e)


# Expenses -----------------------------------------------------------------------------------
def expense_book() -> pd.DataFrame:
    """This session's expense book: the business's saved book when signed in, else created empty on first use."""
    if using_database():
        bid = business_id()
        if st.session_state.get("_exp_bid") != bid:
            st.session_state.expenses = expense_svc.load_book(db(), bid)
            st.session_state._exp_bid = bid
    elif "expenses" not in st.session_state:
        st.session_state.expenses = empty_book()
    return normalize_book(st.session_state.expenses)


def set_expense_book(book: pd.DataFrame) -> str | None:
    """Replace the expense book; when signed in, also save it. Returns an error message if saving failed."""
    st.session_state.expenses = book
    if not using_database():
        return None
    try:
        expense_svc.save_book(db(), business_id(), normalize_book(book.copy()))
    except Exception as e:  # noqa: BLE001
        msg = str(getattr(e, "message", "") or e)
        if "row-level security" in msg or "permission denied" in msg:
            return "Your role can't change expenses. Ask an owner or manager."
        return f"Couldn't save expenses: {msg}"
    return None
