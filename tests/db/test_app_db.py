"""The Streamlit app signed in, end to end: sign-in is faked (tests/fake_supabase.py) but every data call goes
through PostgREST to PostgreSQL as that user, so row-level security and the saved data are real."""

from __future__ import annotations

import html
import json
from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.test_app_smoke import brand, open_analyst, wait_for_data

from tests import test_page_golden as golden
from tests.db.conftest import api_client, new_user, psycopg
from tests.fake_supabase import FakeAuth, FakeBackend

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "frontend" / "app.py")
PASSWORD = "correct-horse"


class HybridClient:
    """Supabase-client stand-in: auth from the fake backend, data from PostgREST as the signed-in user."""

    def __init__(self, backend: FakeBackend, postgrest_url: str):
        self.auth, self.url = FakeAuth(backend), postgrest_url

    def _api(self):
        return api_client(self.url, self.auth.user["id"] if self.auth.user else None)

    def table(self, name):
        return self._api().table(name)

    def schema(self, name):
        return self._api().schema(name)

    def rpc(self, fn, params):
        return self._api().rpc(fn, params)


def register(backend: FakeBackend, uid: str, email: str, full_name: str = "") -> None:
    backend.users[email] = {"id": uid, "email": email, "password": PASSWORD, "meta": {"full_name": full_name}}


@pytest.fixture
def accounts_on(monkeypatch, tmp_path, postgrest_url):
    import services.auth as auth
    import services.ingestion as ingestion
    backend = FakeBackend()
    monkeypatch.setenv("SUPABASE_URL", "https://fake.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "sb_publishable_fake")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(auth, "make_client", lambda url, key: HybridClient(backend, postgrest_url))
    monkeypatch.setattr(ingestion, "DATA_DIR", tmp_path)  # signed in, the local data/ folder is never used
    return backend


def _ok(at):
    assert not at.exception, [e.value for e in at.exception]
    return at


def sign_in(email: str) -> AppTest:
    at = _ok(AppTest.from_file(APP, default_timeout=120).run())
    at.text_input(key="si_email").input(email)
    at.text_input(key="si_pw").input(PASSWORD)
    next(b for b in at.button if b.label == "Sign in").click().run()
    return _ok(wait_for_data(at))


def main_render(at: AppTest) -> dict:
    """What the main area shows (the sidebar differs by design: account box vs local-mode note)."""
    return {"markdown": [m.value.replace("Round Trip Cafe Dashboard", "Dashboard")  # local mode has no business name
                         for m in at.main.markdown if "<style>" not in m.value],
            "captions": [c.value for c in at.main.caption],
            "dataframes": [d.value for d in at.main.dataframe],
            "charts": [golden._decode(json.loads(c.proto.spec)["data"]) for c in at.main.get("plotly_chart")]}


def test_signed_in_overview_shows_the_saved_data_exactly_like_the_csvs(accounts_on, saved, data_dir, monkeypatch):
    register(accounts_on, saved["owner"], "roundtrip@example.com", "Robin Park")
    db_app = sign_in("roundtrip@example.com")
    sidebar = html.unescape(" ".join(m.value for m in db_app.sidebar.markdown))
    assert "Owner" in sidebar and brand(db_app) == "Round Trip Cafe"

    import services.ingestion as ingestion  # the same app in local mode, reading the CSVs
    for k in ("SUPABASE_URL", "SUPABASE_ANON_KEY"):
        monkeypatch.delenv(k)
    monkeypatch.setattr(ingestion, "DATA_DIR", data_dir)
    csv_app = _ok(AppTest.from_file(APP, default_timeout=120).run())
    golden.assert_same_render(main_render(db_app), main_render(csv_app))


def test_questions_are_logged_for_the_business(accounts_on, saved, db_url):
    register(accounts_on, saved["owner"], "roundtrip@example.com")
    at = sign_in("roundtrip@example.com")
    open_analyst(at)
    at.chat_input(key="analyst_input").set_value("Why was August slow?").run()
    _ok(at)
    with psycopg.connect(**db_url) as c:
        rows = c.execute("select question, engine, jsonb_array_length(calls) > 0 from core.analyst_questions "
                         "where business_id = %s and question = 'Why was August slow?'", (saved["business_id"],)).fetchall()
    assert rows and rows[-1] == ("Why was August slow?", "rule-based", True)


def test_sign_out_forgets_the_business_data(accounts_on, saved):
    register(accounts_on, saved["owner"], "roundtrip@example.com")
    at = sign_in("roundtrip@example.com")
    assert "_db_ds" in at.session_state  # the business's data was loaded and cached
    next(b for b in at.button if b.label == "Sign out").click().run()
    _ok(at)
    for k in ("_db_ds", "account", "_sb", "expenses", "upload_results"):
        assert k not in at.session_state, k
    assert "Welcome back" in " ".join(m.value for m in at.markdown)


# Pages driven directly with a signed-in session (AppTest can't switch pages or upload files) ------------------
def _signed_in_page(page: str, pg_url: str, user_id: str, email: str, business_id: str, role: str, root: str,
                    upload_dir: str = "") -> None:
    import sys
    from pathlib import Path
    sys.path.insert(0, root)
    import importlib

    import streamlit as st

    from frontend import session
    from frontend import theme as T
    from services.auth import Account
    from tests.conftest import LAST_90, build_ctx
    from tests.db.test_app_db import HybridClient, register
    from tests.fake_supabase import FakeBackend

    if "_sb" not in st.session_state:
        backend = FakeBackend()
        register(backend, user_id, email)
        client = HybridClient(backend, pg_url)
        client.auth.sign_in_with_password({"email": email, "password": "correct-horse"})
        st.session_state._sb = client
        st.session_state.account = Account(user_id, email, "", [{"business_id": business_id, "name": "Cafe",
                                                                  "role": role}])
        st.session_state.business_id = business_id
    files = {}
    if upload_dir:
        d = Path(upload_dir)
        files = {k: [(p.name, p.read_bytes()) for p in sorted((d / k).glob("*.csv"))] for k in ("transactions", "items")}
    ds = session.business_dataset_now(files.get("transactions", []), files.get("items", []))
    if session.upload_job() is not None:  # uploads save in the background: wait, then reload as the app does
        session.upload_job().wait(60)
        session.upload_progress()
        ds = session.business_dataset_now(files.get("transactions", []), files.get("items", []))
    T.inject()
    if page == "upload_only":
        return
    importlib.import_module(f"frontend.views.{page}").render(build_ctx(ds, *LAST_90))


def _page(page, pg_url, user, role, upload_dir=""):
    at = AppTest.from_function(_signed_in_page, args=(page, pg_url, user["id"], user["email"], user["bid"], role,
                                                      str(ROOT), upload_dir), default_timeout=120)
    return _ok(at.run())


@pytest.fixture
def fresh_cafe(committed, postgrest_url):
    uid = new_user(committed, "Kai", "Fresh Cafe", email=None)
    bid = str(committed.execute("select business_id from public.business_members where user_id = %s", (uid,)).fetchone()[0])
    email = committed.execute("select email from auth.users where id = %s", (uid,)).fetchone()[0]
    return {"id": uid, "email": email, "bid": bid, "url": postgrest_url}


def test_uploading_saves_to_the_business(fresh_cafe, accounts_on, data_dir, tmp_path):
    two_months = tmp_path / "upload"
    for kind in ("transactions", "items"):
        (two_months / kind).mkdir(parents=True)
        for p in sorted((data_dir / kind).glob("*2026-07-01-2026-08-01*.csv")):
            (two_months / kind / p.name).write_bytes(p.read_bytes())
    at = _page("upload_only", fresh_cafe["url"], fresh_cafe, "owner", str(two_months))
    results = at.session_state["upload_results"]
    assert [(r.kind, r.error) for r in results] == [("transactions", None), ("items", None)] and results[0].saved > 500
    from services import dataset
    ds = dataset.load_business_dataset(api_client(fresh_cafe["url"], fresh_cafe["id"]), fresh_cafe["bid"])
    assert ds["tx"]["Day"].dt.strftime("%Y-%m").unique().tolist() == ["2026-07"]


def test_expense_book_is_saved_and_reloaded(fresh_cafe, accounts_on):
    at = _page("expenses", fresh_cafe["url"], fresh_cafe, "owner")
    next(b for b in at.button if b.label == "Sample data").click().run()
    _ok(at)
    from services import expenses
    saved_book = expenses.load_book(api_client(fresh_cafe["url"], fresh_cafe["id"]), fresh_cafe["bid"])
    assert len(saved_book) == 6 and set(saved_book["Status"]) == {"Estimated"}
    again = _page("expenses", fresh_cafe["url"], fresh_cafe, "owner")  # a new session loads it back
    assert len(again.session_state["expenses"]) == 6


def test_viewers_cannot_change_expenses(fresh_cafe, accounts_on, committed):
    viewer = new_user(committed, "Vi", None)
    committed.execute("insert into public.business_members (business_id, user_id, role) values (%s, %s, 'viewer')",
                      (fresh_cafe["bid"], viewer))
    email = committed.execute("select email from auth.users where id = %s", (viewer,)).fetchone()[0]
    at = _page("expenses", fresh_cafe["url"], {**fresh_cafe, "id": viewer, "email": email}, "viewer")
    sample = next(b for b in at.button if b.label == "Sample data")
    assert sample.disabled and next(b for b in at.button if b.label == "Clear").disabled
    # Even if the page didn't disable it, the database refuses the write:
    from services import expenses
    with pytest.raises(Exception, match="row-level security|permission"):
        expenses.save_book(api_client(fresh_cafe["url"], viewer), fresh_cafe["bid"], expenses.sample_book(date(2026, 1, 1)))
