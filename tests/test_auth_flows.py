"""End-to-end account flows through the real Streamlit app, against an in-memory fake Supabase."""

from __future__ import annotations

import html
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.fake_supabase import FakeBackend
from tests.test_app_smoke import brand

APP = str(Path(__file__).resolve().parents[1] / "frontend" / "app.py")


@pytest.fixture
def backend(monkeypatch, tmp_path):
    """Accounts on (fake keys), the fake backend as the Supabase client factory, and no sales data."""
    import services.auth as auth
    import services.ingestion as ingestion
    b = FakeBackend()
    b.add_user("owner@example.com", "correct-horse", "Robin Park", business="Elm Street Cafe")
    monkeypatch.setenv("SUPABASE_URL", "https://fake.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "sb_publishable_fake")
    monkeypatch.setattr(auth, "make_client", b.client)
    monkeypatch.setattr(ingestion, "DATA_DIR", tmp_path)
    return b


def _app() -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _click(at: AppTest, label: str) -> AppTest:
    next(b for b in at.button if b.label == label).click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _texts(at: AppTest) -> str:
    return " ".join([m.value for m in at.markdown] + [e.value for e in at.error] + [s.value for s in at.success]
                    + [i.value for i in at.info])


def _sidebar(at: AppTest) -> str:
    return html.unescape(" ".join(m.value for m in at.sidebar.markdown))


def _on_sign_in_page(at):
    return "Welcome back" in _texts(at)


def _signed_in(at):
    from tests.test_app_smoke import wait_for_data
    wait_for_data(at)  # the business's data loads in the background after signing in
    return "Welcome to Databased" in _texts(at)  # the dashboard's no-data screen


def test_sign_in_page_shows_when_accounts_are_on(backend):
    at = _app()
    assert _on_sign_in_page(at) and not _signed_in(at)


def test_wrong_password_is_rejected_with_friendly_error(backend):
    at = _app()
    at.text_input(key="si_email").input("owner@example.com")
    at.text_input(key="si_pw").input("wrong")
    _click(at, "Sign in")
    assert "don't match an account" in _texts(at)
    assert any(b.label.startswith("New here? Create an account for owner@example.com") for b in at.button)
    assert not _signed_in(at)


def test_invalid_email_never_reaches_the_server(backend):
    at = _app()
    at.text_input(key="si_email").input("not-an-email")
    at.text_input(key="si_pw").input("x")
    _click(at, "Sign in")
    assert "valid email" in _texts(at)


def test_sign_in_then_sign_out(backend):
    at = _app()
    at.text_input(key="si_email").input("Owner@Example.com ")  # trimmed and lower-cased
    at.text_input(key="si_pw").input("correct-horse")
    _click(at, "Sign in")
    assert _signed_in(at)
    sidebar = _sidebar(at)
    assert "Robin Park" in sidebar and "Owner" in sidebar and brand(at) == "Elm Street Cafe"
    _click(at, "Sign out")
    assert _on_sign_in_page(at)
    assert "account" not in at.session_state


def test_sign_up_creates_business_and_signs_in(backend):
    at = _app()
    _click(at, "New here? Create an account")
    at.text_input(key="su_name").input("Sam Ortiz")
    at.text_input(key="su_biz").input("Maple Street Coffee")
    at.text_input(key="su_email").input("sam@example.com")
    at.text_input(key="su_pw").input("long-enough")
    at.text_input(key="su_pw2").input("long-enough")
    _click(at, "Create account")
    assert _signed_in(at)
    assert brand(at) == "Maple Street Coffee"


def test_sign_up_with_email_confirmation_asks_to_confirm(backend):
    backend.confirm_email = True
    at = _app()
    _click(at, "New here? Create an account")
    for k, v in [("su_name", "Sam"), ("su_biz", "Cafe"), ("su_email", "sam@example.com"), ("su_pw", "long-enough"),
                 ("su_pw2", "long-enough")]:
        at.text_input(key=k).input(v)
    _click(at, "Create account")
    assert "We sent a confirmation link to sam@example.com" in _texts(at)
    assert _on_sign_in_page(at)


@pytest.mark.parametrize("pw, pw2, msg", [("short", "short", "at least 8"), ("long-enough", "different", "don't match")])
def test_sign_up_validation(backend, pw, pw2, msg):
    at = _app()
    _click(at, "New here? Create an account")
    for k, v in [("su_name", "Sam"), ("su_biz", "Cafe"), ("su_email", "sam@example.com"), ("su_pw", pw),
                 ("su_pw2", pw2)]:
        at.text_input(key=k).input(v)
    _click(at, "Create account")
    assert msg in _texts(at) and "sam@example.com" not in backend.users


def test_user_without_business_creates_one(backend):
    backend.add_user("new@example.com", "long-enough", "Kai Lennox")  # no business yet
    at = _app()
    at.text_input(key="si_email").input("new@example.com")
    at.text_input(key="si_pw").input("long-enough")
    _click(at, "Sign in")
    assert "Welcome, Kai!" in _texts(at)
    at.text_input[0].input("Kai's Kitchen")
    _click(at, "Create business")
    assert _signed_in(at)
    assert brand(at) == "Kai's Kitchen"


def test_password_reset_with_code(backend):
    at = _app()
    _click(at, "Forgot your password?")
    at.text_input(key="rs_email").input("owner@example.com")
    _click(at, "Email me a code")
    assert backend.reset_codes["owner@example.com"] == "123456"
    at.text_input(key="rs_code").input("000000")
    at.text_input(key="rs_pw").input("new-password")
    at.text_input(key="rs_pw2").input("new-password")
    _click(at, "Set new password and sign in")
    assert "wrong or has expired" in _texts(at)
    at.text_input(key="rs_code").input("123456")
    _click(at, "Set new password and sign in")
    assert _signed_in(at)
    assert backend.users["owner@example.com"]["password"] == "new-password"


def test_confirmation_link_comes_back_to_the_sign_in_page(backend):
    from services import auth
    auth.sign_up(backend.client(), "new@example.com", "long-enough", "long-enough", "Ana", "Ana's Bakery",
                 "https://cafe.example/?confirmed=1")
    assert backend.last_signup_options["email_redirect_to"] == "https://cafe.example/?confirmed=1"
    assert backend.last_signup_options["data"]["business_name"] == "Ana's Bakery"
    auth.sign_up(backend.client(), "other@example.com", "long-enough", "long-enough", "Bo", "Bo's", "javascript:x")
    assert "email_redirect_to" not in backend.last_signup_options  # only web addresses are passed on


def test_landing_from_the_confirmation_link_says_so(backend):
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["confirmed"] = "1"
    at.run()
    assert any("Your email is confirmed" in s.value for s in at.success)
    assert _on_sign_in_page(at) and "confirmed" not in at.query_params


def test_an_expired_confirmation_link_is_explained(backend):
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["confirmed"] = "1"
    at.query_params["error_description"] = "Email link is invalid or has expired"
    at.run()
    assert any("didn't work" in e.value and "expired" in e.value for e in at.error)


def test_signing_in_leaves_no_copy_of_the_form_behind(backend):
    """Sign-in runs in the button's callback, before the page is drawn: the run after the click is already the
    app, so no second (faded) copy of the email and password fields appears."""
    at = _app()
    at.text_input(key="si_email").input("owner@example.com")
    at.text_input(key="si_pw").input("correct-horse")
    _click(at, "Sign in")
    assert not at.exception, [e.value for e in at.exception]
    assert not [w for w in at.text_input if w.key in ("si_email", "si_pw")]
    assert at.session_state["account"].email == "owner@example.com"


def test_a_wrong_password_is_shown_once_under_the_form(backend):
    at = _app()
    at.text_input(key="si_email").input("owner@example.com")
    at.text_input(key="si_pw").input("nope")
    _click(at, "Sign in")
    assert len([e for e in at.error if "don't match" in e.value]) == 1
    assert len([w for w in at.text_input if w.key == "si_email"]) == 1  # one form, not two
