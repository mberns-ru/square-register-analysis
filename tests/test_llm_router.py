"""LLM routing: which provider answers, in what order, and what happens when providers fail."""

from __future__ import annotations

from datetime import date

import pytest

from services.analyst import service
from services.analyst.llm import router as R
from services.analyst.llm.base import LLMProvider, LLMReply, TextPart
from tests.conftest import DATA_MAX, LAST_90
from utils.dates import Period

DEFAULT = Period(LAST_90[0], LAST_90[1], "the last 90 days")


def make_provider(name, label, fail=None, installed=True):
    class P(LLMProvider):
        def chat(self, system, messages, tools, max_tokens):
            if fail:
                raise RuntimeError(fail)
            return LLMReply([TextPart(f"{label} {self.model} says hi")])

        @classmethod
        def installed(cls):
            return installed
    P.name, P.label, P.package = name, label, name
    return P


@pytest.fixture
def providers(monkeypatch):
    """Three fake providers: 'good', 'bad' (always errors) and 'missing' (package not installed)."""
    reg = {"good": make_provider("good", "Good"), "bad": make_provider("bad", "Bad", fail="quota exceeded"),
           "missing": make_provider("missing", "Missing", installed=False)}
    monkeypatch.setattr(R, "PROVIDERS", reg)
    return reg


KEYS = {"good": "k1", "bad": "k2", "missing": "k3"}


def names(cands):
    return [(p.name, p.model) for p in cands]


def test_order_is_requested_then_default_then_fallbacks(providers):
    r = R.LLMRouter(KEYS, "bad:m1", ["good:m2", "bad:m1", "good:m3"])
    assert names(r.candidates()) == [("bad", "m1"), ("good", "m2"), ("good", "m3")]  # duplicate dropped
    assert names(r.candidates("good:m9")) == [("good", "m9"), ("bad", "m1"), ("good", "m2"), ("good", "m3")]


def test_unusable_routes_are_skipped(providers):
    r = R.LLMRouter({"good": None, "bad": "k", "missing": "k"}, "good:m1",
                    ["missing:m2", "nosuch:m3", "bad:m4"])
    assert names(r.candidates()) == [("bad", "m4")]  # no key, not installed, unknown provider


@pytest.mark.parametrize("route", ["anthropic", "anthropic:", ":model", ""])
def test_malformed_routes_fail_fast(route):
    with pytest.raises(ValueError, match="provider:model"):
        R.LLMRouter({}, route if route else "x", [route] if route else ["bad"])


def test_fallback_answers_and_notes_nothing(providers, metrics):
    r = R.LLMRouter(KEYS, "bad:m1", ["good:m2"])
    a = service.ask("hi", metrics, DEFAULT, date(2024, 9, 1), DATA_MAX, 7, router=r)
    assert a.text == "Good m2 says hi" and a.engine == "Good (m2)"


def test_all_failing_falls_back_to_rule_based_with_every_error(providers, metrics):
    providers["bad2"] = make_provider("bad2", "Bad2", fail="timeout")
    r = R.LLMRouter({**KEYS, "bad2": "k"}, "bad:m1", ["bad2:m2"])
    a = service.ask("net sales by weekday", metrics, DEFAULT, date(2024, 9, 1), DATA_MAX, 7, router=r)
    assert a.engine == "rule-based"
    assert a.text.endswith("_(Bad was unavailable: quota exceeded; Bad2 was unavailable: timeout; "
                           "answered with the built-in planner.)_")


def test_request_can_pick_a_provider(providers, metrics):
    r = R.LLMRouter(KEYS, "good:m1")
    a = service.ask("hi", metrics, DEFAULT, date(2024, 9, 1), DATA_MAX, 7, router=r, provider="good:special")
    assert a.engine == "Good (special)"


def test_real_registry_has_anthropic():
    assert "anthropic" in R.PROVIDERS and R.PROVIDERS["anthropic"].label == "Claude"
    assert names(R.LLMRouter({"anthropic": None}, "anthropic:x").candidates()) == []


def test_config_placeholders_parse():
    import config
    R.LLMRouter({}, config.LLM_DEFAULT, config.LLM_FALLBACKS)  # raises if a placeholder is malformed
