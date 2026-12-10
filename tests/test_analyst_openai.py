"""The OpenAI adapter, against a scripted fake `openai` module (no network): the exact Chat Completions requests,
the same answers as Claude for the same conversation, and falling back between providers."""

from __future__ import annotations

import json
import sys
import types
from datetime import date

import pytest

from services.analyst import service
from tests.conftest import DATA_MAX, LAST_90
from tests.snapshot import assert_snapshot
from tests.test_analyst_llm import FakeAnthropic, text, tool
from utils.dates import Period

DEFAULT = Period(LAST_90[0], LAST_90[1], "the last 90 days")
NS = types.SimpleNamespace


def oa_tool(i, fn, raw=None, **args):
    return NS(id=f"call_{i}", type="function", function=NS(name=fn, arguments=raw if raw is not None else json.dumps(args)))


def oa_reply(content=None, calls=None):
    msg = NS(content=content, tool_calls=calls or None)
    return NS(choices=[NS(message=msg, finish_reason="tool_calls" if calls else "stop")])


class FakeOpenAI:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        outer = self

        class Completions:
            def create(self, **kw):
                outer.requests.append({**kw, "tools": [t["function"]["name"] for t in kw["tools"]]})
                r = outer.replies.pop(0)
                if isinstance(r, Exception):
                    raise r
                return r

        self.module = NS(OpenAI=lambda api_key, base_url=None: NS(chat=NS(completions=Completions())))


@pytest.fixture
def openai_fake(monkeypatch):
    def install(replies):
        f = FakeOpenAI(replies)
        monkeypatch.setitem(sys.modules, "openai", f.module)
        return f
    return install


def _ask(q, metrics, keys, default, fallbacks=(), history=None):
    router = service.build_router(keys, default, fallbacks)
    return service.ask(q, metrics, DEFAULT, date(2024, 9, 1), DATA_MAX, 7, history, router=router)


JULY = dict(start="2026-07-01", end="2026-07-31")


def test_openai_wire_format(openai_fake, metrics):
    f = openai_fake([
        oa_reply("Let me check.", [oa_tool(1, "metric_total", metric="net_sales", **JULY),
                                   oa_tool(2, "top_items", n=3, **JULY)]),
        oa_reply("July was solid."),
    ])
    a = _ask("How was July?", metrics, {"openai": "sk-test"}, "openai:gpt-test",
             history=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}])
    assert a.text == "July was solid." and a.engine == "OpenAI (gpt-test)" and len(a.calls) == 2
    first, second = f.requests
    assert first["model"] == "gpt-test" and first["max_completion_tokens"] == service.MAX_TOKENS
    assert [m["role"] for m in first["messages"]] == ["system", "user", "assistant", "user"]
    assert [m["role"] for m in second["messages"][-3:]] == ["assistant", "tool", "tool"]
    assert second["messages"][-3]["tool_calls"][1]["function"]["name"] == "top_items"
    assert second["messages"][-1]["tool_call_id"] == "call_2"
    assert_snapshot("llm_openai_wire", {"requests": f.requests, "answer": {"text": a.text, "calls": a.calls}})


def test_same_conversation_same_answer_on_both_providers(openai_fake, metrics, monkeypatch):
    """Claude and OpenAI asking for the same calls give the same calls, tables and text."""
    claude = FakeAnthropic([("tool_use", [tool(1, "compare_periods", metric="net_sales", a_start="2026-07-01",
                                               a_end="2026-07-31", b_start="2025-07-01", b_end="2025-07-31"),
                                          tool(2, "metric_by", metric="net_sales", by="weekday", **JULY)]),
                            ("end_turn", [text("Up on last year.")])])
    monkeypatch.setitem(sys.modules, "anthropic", claude.module)
    a = _ask("July vs last July?", metrics, {"anthropic": "k"}, "anthropic:claude-test")
    openai_fake([oa_reply(None, [oa_tool(1, "compare_periods", metric="net_sales", a_start="2026-07-01",
                                         a_end="2026-07-31", b_start="2025-07-01", b_end="2025-07-31"),
                                 oa_tool(2, "metric_by", metric="net_sales", by="weekday", **JULY)]),
                 oa_reply("Up on last year.")])
    b = _ask("July vs last July?", metrics, {"openai": "k"}, "openai:gpt-test")
    assert (a.text, a.calls, [t for t, _ in a.tables]) == (b.text, b.calls, [t for t, _ in b.tables])
    assert len(a.tables) == 1 and a.tables[0][1].equals(b.tables[0][1])  # the weekday table, identical


def test_invalid_json_arguments_are_reported_to_the_model(openai_fake, metrics):
    f = openai_fake([oa_reply(None, [oa_tool(1, "metric_total", raw='{"metric": "tips", ')]),
                     oa_reply("Sorry.")])
    a = _ask("tips?", metrics, {"openai": "k"}, "openai:gpt-test")
    tool_msg = f.requests[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and "weren't valid JSON" in tool_msg["content"] and a.calls == []
    assert f.requests[1]["messages"][-2]["tool_calls"][0]["function"]["arguments"] == '{"metric": "tips", '


def test_gives_up_after_ten_rounds(openai_fake, metrics):
    f = openai_fake([oa_reply(None, [oa_tool(i, "metric_total", metric="tips", **JULY)]) for i in range(10)])
    a = _ask("loop", metrics, {"openai": "k"}, "openai:gpt-test")
    assert "couldn't finish" in a.text and len(f.requests) == 10


def test_openai_failing_falls_back_to_claude(openai_fake, metrics, monkeypatch):
    openai_fake([RuntimeError("rate limited")])
    claude = FakeAnthropic([("end_turn", [text("Claude answered.")])])
    monkeypatch.setitem(sys.modules, "anthropic", claude.module)
    a = _ask("hi", metrics, {"openai": "k", "anthropic": "k"}, "openai:gpt-test", ["anthropic:claude-test"])
    assert a.text == "Claude answered." and a.engine == "Claude (claude-test)"
