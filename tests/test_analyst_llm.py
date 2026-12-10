"""The LLM analyst's tool-use loop, against a scripted fake `anthropic` module (no network).

Records every request sent to the API (model, system prompt, tools, messages) and the final Answer, so the
Step 5 split into services/analyst/llm/* must keep the exact wire format and behavior.
"""

from __future__ import annotations

import sys
import types
from datetime import date

import pytest

from tests.conftest import DATA_MAX, LAST_90
from tests.snapshot import assert_snapshot
from utils.dates import Period

MODEL = "claude-test-model"
KEY = "sk-test"
DEFAULT = Period(LAST_90[0], LAST_90[1], "the last 90 days")
HISTORY = [{"role": "user", "content": f"q{i}"} if i % 2 == 0 else {"role": "assistant", "content": f"a{i}"}
           for i in range(16)]  # only the last 12 may be sent


def _block_dict(b):
    return dict(vars(b)) if isinstance(b, types.SimpleNamespace) else b


def _plain(msgs):
    """Messages as plain data (SDK-style block objects and dict blocks serialize the same way)."""
    out = []
    for m in msgs:
        c = m["content"]
        out.append({"role": m["role"], "content": c if isinstance(c, str) else [_block_dict(b) for b in c]})
    return out


def text(t):
    return types.SimpleNamespace(type="text", text=t)


def tool(i, fn, **inp):
    return types.SimpleNamespace(type="tool_use", id=f"tu_{i}", name=fn, input=inp)


class FakeAnthropic:
    """Scripted replies; records each request. A reply that is an Exception is raised instead."""

    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        outer = self

        class Messages:
            def create(self, **kw):
                outer.requests.append({**kw, "tools": [t["name"] for t in kw["tools"]],
                                       "messages": _plain(kw["messages"])})
                r = outer.replies.pop(0)
                if isinstance(r, Exception):
                    raise r
                stop, content = r
                return types.SimpleNamespace(stop_reason=stop, content=content)

        self.module = types.SimpleNamespace(Anthropic=lambda api_key: types.SimpleNamespace(
            messages=Messages(), api_key=api_key))


@pytest.fixture
def fake(monkeypatch):
    def install(replies):
        f = FakeAnthropic(replies)
        monkeypatch.setitem(sys.modules, "anthropic", f.module)
        monkeypatch.setenv("ANTHROPIC_MODEL", MODEL)
        return f
    return install


def _ask(q, metrics, history=None):
    """Calls the analyst the way the app does, with an Anthropic key and MODEL as the default model."""
    from services.analyst import service
    router = service.build_router({"anthropic": KEY}, default=f"anthropic:{MODEL}")
    return service.ask(q, metrics, DEFAULT, date(2024, 9, 1), DATA_MAX, 7, history, router=router)


def _record(f, a):
    return {"requests": f.requests, "answer": {"text": a.text, "calls": a.calls, "engine": a.engine,
                                               "tables": [t for t, _ in a.tables]}}


def test_two_rounds_of_tool_calls(fake, metrics):
    f = fake([
        ("tool_use", [text("Let me check."),
                      tool(1, "metric_total", metric="net_sales", start="2026-07-01", end="2026-07-31"),
                      tool(2, "top_items", start="2026-07-01", end="2026-07-31", n=3)]),
        ("tool_use", [tool(3, "compare_periods", metric="net_sales", a_start="2026-07-01", a_end="2026-07-31",
                           b_start="2025-07-01", b_end="2025-07-31")]),
        ("end_turn", [text("July net sales were up on last year.")]),
    ])
    a = _ask("How was July?", metrics, HISTORY)
    assert a.text == "July net sales were up on last year." and len(a.calls) == 3
    assert [m["role"] for m in f.requests[0]["messages"]] == ["user", "assistant"] * 6 + ["user"]  # last 12 + q
    assert_snapshot("llm_two_rounds", _record(f, a))


def test_tool_errors_are_reported_back_to_the_model(fake, metrics):
    f = fake([
        ("tool_use", [tool(1, "drop_table", name="x"), tool(2, "metric_total", metric="bogus", start="2026-07-01",
                                                          end="2026-07-31")]),
        ("end_turn", [text("Sorry, I couldn't get that.")]),
    ])
    a = _ask("Delete everything", metrics)
    results = f.requests[1]["messages"][-1]["content"]
    assert all(r["content"].startswith("error:") for r in results) and a.calls == []
    assert_snapshot("llm_tool_errors", _record(f, a))


def test_gives_up_after_ten_rounds(fake, metrics):
    f = fake([("tool_use", [tool(i, "metric_total", metric="tips", start="2026-07-01", end="2026-07-31")])
              for i in range(10)])
    a = _ask("Loop forever", metrics)
    assert "couldn't finish" in a.text and len(f.requests) == 10 and len(a.calls) == 10
    assert_snapshot("llm_gives_up", _record(f, a))


def test_api_failure_falls_back_to_rule_based(fake, metrics):
    f = fake([RuntimeError("overloaded")])
    a = _ask("net sales by weekday", metrics)
    assert a.engine == "rule-based" and len(f.requests) == 1
    assert_snapshot("llm_fallback", _record(f, a))


def test_an_empty_final_reply_still_says_something(fake, metrics):
    # A thinking model can spend its whole token budget thinking and stop with no text: don't show a blank answer.
    fake([("tool_use", [tool(1, "metric_total", metric="net_sales", start="2026-07-01", end="2026-07-31")]),
          ("max_tokens", [])])
    a = _ask("How was July?", metrics)
    assert "stopped before writing an answer" in a.text and len(a.calls) == 1 and a.engine.startswith("Claude")


def test_tables_get_readable_titles(fake, metrics):
    fake([("tool_use", [tool(1, "metric_by", metric="net_sales", start="2026-07-01", end="2026-07-31", by="week"),
                        tool(2, "metric_by", metric="avg_ticket", start="2026-07-01", end="2026-07-31", by="daypart"),
                        tool(3, "metric_by", metric="net_sales", start="2025-07-01", end="2025-07-31", by="week"),
                        tool(4, "refunds_by_reason", start="2026-07-01", end="2026-07-31")]),
          ("end_turn", [text("Done.")])])
    a = _ask("How was July?", metrics)
    assert [t for t, _ in a.tables] == ["Net sales by week", "Average ticket by daypart",
                                        "Net sales by week (2025-07-01 to 2025-07-31)", "Refunds by reason"]


def test_answer_tables_display_tidily(metrics):
    from frontend.views.analyst import _for_display
    shown = _for_display(metrics.metric_by("net_sales", "2026-07-01", "2026-07-31", "week"))
    assert list(shown.columns) == ["Week", "Net sales"]
    assert str(shown["Week"].iloc[0]) == "2026-06-29"  # a date, not "2026-06-29 00:00:00"
