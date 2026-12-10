"""Everything the Streamlit app keeps per browser session, plus settings and caching.

When accounts are on and a business is selected, data lives in the database: uploads are saved there, the
business's saved data is what the pages show, the expense book is loaded from and saved to it, and analyst
questions are logged. That happens through a backend (frontend/backend.py): directly with the services and this
session's Supabase client, or, when API_URL is set, through the FastAPI backend. In local mode (neither Supabase
keys nor API_URL) everything stays in this session, from CSVs.

services/ is framework-free; this module is the glue between it and Streamlit:
- settings: environment variables first, then .streamlit/secrets.toml
- the dataset cache (one parsed copy per distinct set of export files)
- accounts: one Supabase client per browser session, the signed-in Account and the selected business
- the expense book (kept in the session until it is saved to the database)
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from frontend.i18n import t

import config
from services import auth, ingestion
from services.analyst.llm.anthropic import AnthropicProvider
from services.analyst.llm.router import LLMRouter, from_settings
from services.expenses import empty_book, normalize_book
from utils.logging import get_logger


# Settings -----------------------------------------------------------------------------------
def setting(name: str) -> str | None:
    """A setting by its environment-variable name (environment, then .streamlit/secrets.toml; see config.py)."""
    return config.get_settings().lookup(name)


def anthropic_key() -> str | None:
    return setting("ANTHROPIC_API_KEY")


def anthropic_ready() -> bool:
    """Claude can be called directly (receipt reading): an API key is set and the package is installed."""
    return bool(anthropic_key()) and AnthropicProvider.installed()


def anthropic_model() -> str:
    """The Claude model for direct calls (receipt reading): ANTHROPIC_MODEL, else the default route's model."""
    s = config.get_settings()
    provider, _, model = s.llm_default.partition(":")
    return s.anthropic_model or (model if provider == "anthropic" else "claude-sonnet-5-5")


def llm_router() -> LLMRouter:
    """The analyst's LLM router: LLM_DEFAULT, then LLM_FALLBACKS; LLM_CHOICES may also be picked. Keys and
    the default model's override (ANTHROPIC_MODEL / OPENAI_MODEL) come from settings."""
    s = config.get_settings()
    return from_settings(s.lookup, s.llm_default, s.llm_fallbacks, s.llm_choices)


def supabase_config() -> tuple[str, str] | None:
    s = config.get_settings()
    url, key = s.supabase_url, s.supabase_anon_key
    return (url, key) if url and key else None


def api_url() -> str | None:
    return config.get_settings().api_url


def api_mode() -> bool:
    """The app works through the API (API_URL set) instead of calling the services itself."""
    return api_url() is not None


def auth_enabled() -> bool:
    """Accounts are on with Supabase keys or an API to talk to; otherwise the app runs in local mode."""
    return api_mode() or supabase_config() is not None


# Data ---------------------------------------------------------------------------------------
@st.cache_resource(show_spinner="Reading exports…", max_entries=3)
def load_dataset(signature: tuple, _tx_sources: list, _item_sources: list) -> dict:
    """Loaded once per distinct set of files (signature) and shared, not copied, across reruns and sessions."""
    return ingestion.load_dataset(_tx_sources, _item_sources)


# Accounts -----------------------------------------------------------------------------------
# Cleared on sign-out, so the next person using this browser starts clean (incl. cached business data).
_SESSION_KEYS = ("_sb", "_backend", "account", "business_id", "auth_mode", "analyst_log", "_db_ds", "_load_job",
                 "_refresh_job", "_db_stamp", "_last_upload_check", "_pins_db", "_saved_sig", "upload_results", "_upload_job", "_upload_pending", "_exp_bid", "expenses", "exp_queue", "exp_chat", "analyst_model")


def db():
    """This browser session's Supabase client (carries the signed-in user's token). Direct mode only."""
    if "_sb" not in st.session_state:
        url, key = supabase_config()  # type: ignore[misc]
        st.session_state._sb = auth.make_client(url, key)
    return st.session_state._sb


def backend():
    """This browser session's backend: the API when API_URL is set, else the services with db()."""
    if "_backend" not in st.session_state:
        from frontend.backend import ApiBackend, DirectBackend
        st.session_state._backend = ApiBackend(api_url()) if api_mode() else DirectBackend(db())
    return st.session_state._backend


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
    return _start(backend().sign_in(email, password))


def confirmed_url() -> str | None:
    """This app's own address with ?confirmed=1: where the email confirmation link brings people back to, so they
    land on the sign-in page with a "confirmed" message (wherever the app runs: localhost or Streamlit Cloud)."""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(st.context.url or "")
    except Exception:  # noqa: BLE001 - no browser context (tests, scripts)
        return None
    return f"{parts.scheme}://{parts.netloc}/?confirmed=1" if parts.scheme and parts.netloc else None


def sign_up(email: str, password: str, confirm: str, full_name: str, business_name: str) -> auth.Account | None:
    acct = backend().sign_up(email, password, confirm, full_name, business_name, confirmed_url())
    return _start(acct) if acct is not None else None


def send_reset_code(email: str) -> None:
    backend().send_reset_code(email)


def reset_password(email: str, code: str, new_password: str, confirm: str) -> auth.Account:
    return _start(backend().reset_password(email, code, new_password, confirm))


def create_business(name: str) -> None:
    acct = current_account()
    if not name.strip():
        raise auth.AuthError("Please enter your business name.")
    backend().create_business(acct, name.strip())
    _start(acct)


def sign_out() -> None:
    if "_backend" in st.session_state:
        st.session_state._backend.sign_out()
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


def can(perm: str) -> bool:
    """May the signed-in person do `perm` ("upload" or a utils.security.PERMISSIONS switch) at the selected
    business? Everything is allowed in local mode (no accounts)."""
    if not using_database():
        return True
    return current_account().can(perm, business_id())


def can_upload() -> bool:
    """Everyone at a business uploads its sales data (an app admin's read-only view doesn't)."""
    return can("upload")


def can_edit() -> bool:
    """May edit expenses and receipts."""
    return can("edit_expenses")


def can_view_pnl() -> bool:
    return can("view_pnl")


def can_use_analyst() -> bool:
    return can("use_analyst")


def is_admin() -> bool:
    acct = current_account()
    return bool(acct and acct.is_admin)


def can_manage_team() -> bool:
    """People with the manage_team switch (owners always), organisation owners/admins, and app admins."""
    return using_database() and can("manage_team")


def refresh_account() -> None:
    """Reload the signed-in account's memberships and app role (after team changes)."""
    acct = current_account()
    if acct is not None:
        backend().refresh(acct)
        _start(acct)


def upload_job():
    """The background save in progress (or just finished) for this session, if any."""
    return st.session_state.get("_upload_job")


def _start_upload(bid: str, tx_sources: list, item_sources: list, sig: tuple) -> None:
    from frontend.upload_jobs import new_job
    st.session_state._upload_job = new_job(bid, tx_sources, item_sources, sig).start(backend())
    st.session_state._saved_sig = sig


def upload_progress() -> bool:
    """Called on a timer while a save runs. When the job is done: keep its results, drop the cached data so the
    next run reloads it with the new rows, start any files added meanwhile, and return True (time to rerun)."""
    job = upload_job()
    if job is None or not job.finished:
        return False
    st.session_state.upload_results = job.results
    st.session_state.pop("_upload_job", None)
    refresh_in_background()  # the pages keep showing the current data until the new data is in
    pending = st.session_state.pop("_upload_pending", None)
    if pending is not None:
        _start_upload(*pending)
    return True


def load_job():
    """The background load of the selected business's data, if one has started."""
    return st.session_state.get("_load_job")


def refresh_job():
    """A background reload of data already showing (after an upload, or a teammate's), if one is running."""
    return st.session_state.get("_refresh_job")


def refresh_in_background() -> None:
    """Reload the business's data in the background while the pages keep showing what's loaded; the pages switch
    to the new data on the next run after it arrives (see watch_for_new_data)."""
    bid = business_id()
    cached = st.session_state.get("_db_ds")
    if cached is None or cached[0] != bid:  # nothing showing yet: an ordinary first load will happen
        st.session_state.pop("_db_ds", None)
        return
    job = refresh_job()
    if job is None or job.business_id != bid:
        from frontend.upload_jobs import LoadJob
        st.session_state._refresh_job = LoadJob(bid).start(backend())


def watch_for_new_data(check_every: float = 60.0) -> None:
    """While signed in: switch the pages to freshly loaded data as soon as a background reload finishes, and about
    once a minute check whether anyone at the business uploaded since this session's data was loaded (if so,
    reload in the background). Runs as a small fragment; the whole app reruns only when there's new data."""
    import time

    if not using_database():
        return

    @st.fragment(run_every=3.0)
    def _watch():
        job = refresh_job()
        if job is not None:
            if job.finished:
                st.rerun()  # the whole app, which swaps in the new data (business_dataset)
            st.caption(t("Updating with the latest uploads…"))
            return
        up = upload_job()
        if up is not None and not up.finished:
            return  # mid-upload every saved file is "new data": reload once, when the whole upload is done
        if time.monotonic() - st.session_state.get("_last_upload_check", 0.0) < check_every:
            return
        st.session_state._last_upload_check = time.monotonic()
        loaded = st.session_state.get("_db_stamp")
        try:
            newest = backend().latest_upload(business_id())
        except Exception:  # noqa: BLE001 - a missed check just waits for the next one
            return
        if loaded is not None and loaded[0] == business_id() and newest != loaded[1]:
            refresh_in_background()
            st.caption(t("Updating with the latest uploads…"))
    _watch()


def business_dataset(tx_sources: list, item_sources: list) -> dict | None:
    """The business's saved data, cached for this session until a save finishes or the business changes; None
    while it is still loading in the background (the first time, or after a save or a switch of business).
    Newly uploaded files are saved in the background (frontend/upload_jobs.py): the app keeps working with the
    data saved so far and reloads when the save is done."""
    bid = business_id()
    if tx_sources or item_sources:
        sig = (bid, ingestion.signature(tx_sources), ingestion.signature(item_sources))
        if st.session_state.get("_saved_sig") != sig:
            job = upload_job()
            if job is not None and not job.finished:  # one save at a time: these files go next
                if st.session_state.get("_upload_pending", (None,) * 4)[3] != sig:
                    st.session_state._upload_pending = (bid, tx_sources, item_sources, sig)
            else:
                _start_upload(bid, tx_sources, item_sources, sig)
    cached = st.session_state.get("_db_ds")
    if cached is not None and cached[0] == bid:
        rj = refresh_job()
        if rj is not None and rj.finished and rj.business_id == bid:  # fresher data arrived in the background
            st.session_state.pop("_refresh_job", None)
            if rj.error:
                get_logger(__name__).warning("background refresh failed: %s", rj.error)
            else:
                st.session_state._db_ds = cached = (bid, rj.result)
                st.session_state._db_stamp = (bid, rj.stamp)
        return cached[1]
    job = load_job()
    if job is None or job.business_id != bid:  # load in the background; the app is usable meanwhile
        from frontend.upload_jobs import LoadJob
        job = st.session_state._load_job = LoadJob(bid).start(backend())
    if not job.finished:
        return None
    st.session_state.pop("_load_job", None)
    if job.error:
        get_logger(__name__).warning("loading business data failed: %s", job.error)
        st.error(job.error, icon=":material/hourglass_empty:")
        st.stop()
    st.session_state._db_ds = (bid, job.result)
    st.session_state._db_stamp = (bid, job.stamp)
    return job.result


def business_dataset_now(tx_sources: list, item_sources: list, timeout: float = 120) -> dict | None:
    """business_dataset(), waiting for a background load or refresh to finish (for scripts and tests)."""
    ds = business_dataset(tx_sources, item_sources)
    for job in (load_job(), refresh_job()):
        if job is not None and not job.finished:
            job.wait(timeout)
            ds = business_dataset(tx_sources, item_sources)
    return ds


def log_question(question: str, answer) -> None:
    """Record an analyst question for the business (signed in, direct mode; the API logs its own). Never
    interrupts the answer."""
    if not using_database() or api_mode():
        return
    try:
        backend().log_question(business_id(), question, answer)
    except Exception as e:  # noqa: BLE001
        get_logger(__name__).warning("couldn't log analyst question: %s", e)


def llm_options() -> list[tuple[str, str]]:
    """Models the analyst may use now: the API's when working through it, else this app's settings."""
    if api_mode() and using_database():
        try:
            return backend().llm_options()
        except Exception:  # noqa: BLE001
            return []
    return llm_router().options()


def answer(question: str, metrics, period, data_min, data_max, window: int, history: list[dict],
           provider: str | None):
    """Answer an analyst question: by the API (its keys and router) when working through it, else here."""
    if api_mode() and using_database():
        return backend().ask(business_id(), question, period.start, period.end, history, provider)
    from services.analyst.service import ask
    return ask(question, metrics, period, data_min, data_max, window, history, router=llm_router(),
               provider=provider)


# Receipts -----------------------------------------------------------------------------------
def can_store_receipts() -> bool:
    """Receipt files can be kept with expenses: signed in to a business, and storage reachable."""
    return using_database() and backend().can_store_receipts()


def store_receipt(name: str, data: bytes, content_type: str) -> str:
    return backend().store_receipt(business_id(), name, data, content_type)


def receipt_url(path: str) -> str:
    return backend().receipt_url(business_id(), path)


# Expenses -----------------------------------------------------------------------------------
def expense_book() -> pd.DataFrame:
    """This session's expense book: the business's saved book when signed in, else created empty on first use."""
    if using_database():
        bid = business_id()
        if st.session_state.get("_exp_bid") != bid:
            st.session_state.expenses = backend().load_book(bid)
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
        backend().save_book(business_id(), normalize_book(book.copy()))
    except Exception as e:  # noqa: BLE001
        msg = str(getattr(e, "message", "") or e)
        if "row-level security" in msg or "permission denied" in msg or "permission to edit expenses" in msg:
            return "You don't have permission to change expenses. Ask an owner."
        return f"Couldn't save expenses: {msg}"
    return None
