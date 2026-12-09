"""The Streamlit app in API mode (API_URL set): every account and data operation goes over HTTP to the FastAPI
backend (FastAPI's TestClient stands in for the network), which talks to PostgREST and PostgreSQL. The pages must
look exactly as they do from the CSVs."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.test_app_smoke import open_analyst, wait_for_data

from tests import test_page_golden as golden
from tests.db.conftest import make_jwt, new_user
from tests.db.test_app_db import main_render, register

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "frontend" / "app.py")
PASSWORD = "correct-horse"


@pytest.fixture
def api_mode(api, monkeypatch, tmp_path):
    """The app pointed at the API (the `api` fixture's TestClient); no Supabase keys on the app side."""
    import frontend.backend as fb
    import services.ingestion as ingestion
    monkeypatch.setattr(fb, "make_http", lambda base_url: api.client)
    monkeypatch.setenv("API_URL", "http://testserver")
    monkeypatch.setattr(ingestion, "DATA_DIR", tmp_path)
    return api



def _ok(at):
    assert not at.exception, [e.value for e in at.exception]
    return at


def sign_in(email):
    at = _ok(AppTest.from_file(APP, default_timeout=120).run())
    at.text_input(key="si_email").input(email)
    at.text_input(key="si_pw").input(PASSWORD)
    next(b for b in at.button if b.label == "Sign in").click().run()
    return _ok(wait_for_data(at))


def test_overview_through_the_api_matches_the_csvs(api_mode, saved, data_dir, monkeypatch):
    register(api_mode.backend, saved["owner"], "roundtrip@example.com", "Robin Park")
    at = sign_in("roundtrip@example.com")
    assert at.session_state["_backend"].api and "Round Trip Cafe" in " ".join(m.value for m in at.sidebar.markdown)
    import services.ingestion as ingestion  # the same app in local mode, from the CSVs
    for k in ("API_URL", "SUPABASE_URL", "SUPABASE_ANON_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(ingestion, "DATA_DIR", data_dir)
    golden.assert_same_render(main_render(at), main_render(_ok(AppTest.from_file(APP, default_timeout=120).run())))


def test_wrong_password_through_the_api(api_mode, saved):
    register(api_mode.backend, saved["owner"], "roundtrip@example.com")
    at = _ok(AppTest.from_file(APP, default_timeout=120).run())
    at.text_input(key="si_email").input("roundtrip@example.com")
    at.text_input(key="si_pw").input("nope")
    next(b for b in at.button if b.label == "Sign in").click().run()
    assert any("don't match an account" in e.value for e in at.error)


def test_questions_go_to_the_api_and_are_logged_there(api_mode, saved, db_url):
    import psycopg
    register(api_mode.backend, saved["owner"], "roundtrip@example.com")
    at = sign_in("roundtrip@example.com")
    q = f"Top 5 items in Q2 2026 ({uuid.uuid4().hex[:6]})"
    open_analyst(at)
    at.chat_input(key="analyst_input").set_value(q).run()
    _ok(at)
    answer = at.session_state.analyst_log[-1][2]
    assert answer.engine == "rule-based" and answer.tables and answer.tables[0][1].columns[0] == "Item"
    with psycopg.connect(**db_url) as c:
        assert c.execute("select count(*) from core.analyst_questions where question = %s", (q,)).fetchone() == (1,)


# Operations driven through a signed-in API session ------------------------------------------------------
def _api_page(page: str, email: str, password: str, root: str, upload_dir: str = "") -> None:
    import sys
    from pathlib import Path
    sys.path.insert(0, root)
    import importlib

    import streamlit as st

    from frontend import session
    from frontend import theme as T
    from tests.conftest import LAST_90, build_ctx

    if "_backend" not in st.session_state:
        st.session_state._backend = session.backend()  # an ApiBackend: API_URL is set
        session.sign_in(email, password)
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
    importlib.import_module(f"frontend.views.{page}").render(build_ctx(ds, *LAST_90))  # works with no data too


@pytest.fixture
def fresh(api_mode, committed):
    email = f"kai-{uuid.uuid4().hex[:6]}@example.com"
    uid = new_user(committed, "Kai", f"Api Mode Cafe {email[4:10]}", email=email)
    register(api_mode.backend, uid, email, "Kai")
    bid = str(committed.execute("select business_id from public.business_members where user_id = %s", (uid,)).fetchone()[0])
    return {"id": uid, "email": email, "bid": bid}


def _page(page, user, upload_dir=""):
    at = AppTest.from_function(_api_page, args=(page, user["email"], PASSWORD, str(ROOT), upload_dir), default_timeout=120)
    return _ok(at.run())


def test_upload_and_expenses_through_the_api(fresh, api_mode, data_dir, tmp_path):
    july = tmp_path / "july"
    for kind in ("transactions", "items"):
        (july / kind).mkdir(parents=True)
        for p in (data_dir / kind).glob("*2026-07-01-2026-08-01*.csv"):
            (july / kind / p.name).write_bytes(p.read_bytes())
    at = _page("upload_only", fresh, str(july))
    results = at.session_state["upload_results"]
    assert [(r.kind, r.error) for r in results] == [("transactions", None), ("items", None)] and results[0].saved > 500
    ds = at.session_state["_db_ds"][1]
    assert ds["tx"]["Day"].dt.strftime("%Y-%m").unique().tolist() == ["2026-07"] and not ds["items"].empty

    exp = _page("expenses", fresh)
    next(b for b in exp.button if b.label == "Sample data").click().run()
    _ok(exp)
    assert len(_page("expenses", fresh).session_state["expenses"]) == 6  # saved through the API, reloaded


def test_team_through_the_api(fresh, api_mode, committed):
    other = f"teammate-{uuid.uuid4().hex[:6]}@example.com"
    new_user(committed, "Tee", None, email=other)
    at = _page("settings", fresh)
    at.text_input(key="team_add_email").input(other)
    next(b for b in at.button if b.label == "Add to team").click().run()
    assert any("Added" in s.value for s in at.success), [e.value for e in at.error]


def test_expired_access_tokens_are_refreshed(api_mode, fresh):
    from frontend.backend import ApiBackend
    be = ApiBackend("http://testserver")
    be.sign_in(fresh["email"], PASSWORD)
    be.tokens = {**be.tokens, "access_token": make_jwt(fresh["id"], ttl=-60)}  # expired a minute ago
    team = be.list_team(fresh["bid"])
    assert [m["email"] for m in team] == [fresh["email"]]
    assert be.tokens["access_token"] != make_jwt(fresh["id"], ttl=-60)  # a new token was obtained
