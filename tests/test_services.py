"""services/ must work without Streamlit (the FastAPI backend will import it), and its new explicit APIs."""

from __future__ import annotations

import subprocess
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from services import auth
from tests.fake_supabase import FakeBackend

ROOT = Path(__file__).resolve().parents[1]


def test_services_import_without_streamlit():
    """Import every services module in a fresh interpreter where `import streamlit` fails."""
    mods = sorted(".".join(p.relative_to(ROOT).with_suffix("").parts) for p in (ROOT / "services").rglob("*.py"))
    code = ("import sys; sys.modules['streamlit'] = None\n"  # makes any `import streamlit` raise ImportError
            "import importlib\n" + "".join(f"importlib.import_module({m!r})\n" for m in mods))
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "services.auth" in mods and "services.ingestion" in mods


def test_no_streamlit_in_services_source():
    for f in (ROOT / "services").rglob("*.py"):
        assert "streamlit" not in f.read_text(), f"{f.relative_to(ROOT)} mentions streamlit"


# auth ---------------------------------------------------------------------------------------
@pytest.fixture
def backend():
    b = FakeBackend()
    b.add_user("owner@example.com", "correct-horse", "Robin Park", business="Elm Street Cafe")
    return b


def test_sign_in_returns_account_with_businesses(backend):
    acct = auth.sign_in(backend.client(), " Owner@Example.com", "correct-horse")
    assert (acct.email, acct.full_name) == ("owner@example.com", "Robin Park")
    assert [(b["name"], b["role"]) for b in acct.businesses] == [("Elm Street Cafe", "owner")]


@pytest.mark.parametrize("email, pw, msg", [
    ("bad", "x", "valid email"), ("owner@example.com", "", "enter your password"),
    ("owner@example.com", "nope", "don't match an account"),
])
def test_sign_in_errors_are_friendly(backend, email, pw, msg):
    with pytest.raises(auth.AuthError, match=msg):
        auth.sign_in(backend.client(), email, pw)


def test_sign_up_existing_email_is_reported(backend):
    with pytest.raises(auth.AuthError, match="already exists"):
        auth.sign_up(backend.client(), "owner@example.com", "long-enough", "long-enough", "Robin", "Cafe")


def test_sign_up_waiting_for_confirmation_returns_none(backend):
    backend.confirm_email = True
    assert auth.sign_up(backend.client(), "new@example.com", "long-enough", "long-enough", "New", "Cafe") is None
    assert "new@example.com" in backend.users


def test_create_business_and_account_business_choice(backend):
    c = backend.client()
    acct = auth.sign_in(c, "owner@example.com", "correct-horse")
    auth.create_business(c, acct, "  Aardvark Bakery ")
    assert [b["name"] for b in acct.businesses] == ["Aardvark Bakery", "Elm Street Cafe"]  # sorted by name
    second = acct.businesses[1]["business_id"]
    assert acct.business(second)["name"] == "Elm Street Cafe"
    assert acct.business(None)["name"] == "Aardvark Bakery" and acct.business("missing")["name"] == "Aardvark Bakery"
    with pytest.raises(auth.AuthError, match="business name"):
        auth.create_business(c, acct, "   ")


def test_sign_out_never_raises():
    class Broken:
        class auth:  # noqa: N801
            @staticmethod
            def sign_out():
                raise RuntimeError("network down")
    auth.sign_out(Broken())


def test_friendly_error_mapping():
    assert "couldn't send the email" in str(auth._friendly(Exception("Error sending confirmation email")))
    assert "Too many attempts" in str(auth._friendly(Exception("Too Many Requests")))
    assert str(auth._friendly(Exception("something new"))) == "something new"


# expenses -----------------------------------------------------------------------------------
def test_normalize_book():
    from services.expenses import COLUMNS, normalize_book
    assert list(normalize_book(None).columns) == COLUMNS and normalize_book(None).empty
    old = pd.DataFrame([{"Amount": 5.0, "Category": "Rent", "Frequency": "Monthly"}])  # e.g. an older CSV
    out = normalize_book(old)
    assert list(out.columns) == COLUMNS and out.loc[0, "Status"] == "Estimated" and out.loc[0, "Vendor"] is None


# analyst ------------------------------------------------------------------------------------
def test_ask_without_key_uses_rule_based(metrics):
    from services.analyst.service import ask, claude_available
    from utils.dates import Period
    assert not claude_available(None) and not claude_available("")
    a = ask("net sales by weekday", metrics, Period(date(2026, 6, 3), date(2026, 8, 31), "x"),
            date(2024, 9, 1), date(2026, 8, 31), 7)
    assert a.engine == "rule-based" and a.calls


def test_ask_falls_back_when_claude_fails(metrics, monkeypatch):
    import services.analyst.service as svc
    from utils.dates import Period
    monkeypatch.setattr(svc, "claude_available", lambda key: key == "sk-test")

    def boom(*args):
        assert args[-1] == "sk-test"  # the key is passed through, not read from settings
        raise RuntimeError("API down")
    monkeypatch.setattr(svc, "answer_claude", boom)
    a = svc.ask("net sales by weekday", metrics, Period(date(2026, 6, 3), date(2026, 8, 31), "x"),
                date(2024, 9, 1), date(2026, 8, 31), 7, api_key="sk-test")
    assert a.engine == "rule-based" and "Claude was unavailable: API down" in a.text
