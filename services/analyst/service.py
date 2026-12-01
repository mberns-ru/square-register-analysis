"""AI analyst: turns a plain-language question into calls to approved metric functions.

ask() lets an LLM plan the calls through tool use when a router with a usable provider is given (see
services/analyst/llm/), and otherwise, or when every provider fails, uses the rule-based planner. Either way the
answer only ever contains numbers returned by approved functions, and lists every call it made.
"""

from __future__ import annotations

import json
from datetime import date

import pandas as pd

from services.analyst.answer import Answer
from services.analyst.llm.base import LLMProvider, ToolResult
from services.analyst.llm.router import LLMRouter, LLMUnavailable
from services.analyst.rule_based import answer_rule_based
from services.metrics import REGISTRY, Metrics, call, fmt_call, tool_specs
from utils.dates import Period

MAX_TOOL_ROUNDS = 6
MAX_TOKENS = 900
HISTORY_TURNS = 6
N_FUNCTIONS = len(REGISTRY)

__all__ = ["Answer", "LLMRouter", "N_FUNCTIONS", "answer_with_llm", "ask", "build_router"]


def build_router(api_keys: dict[str, str | None], default: str, fallbacks: list[str] | tuple = ()) -> LLMRouter:
    """A router over the given API keys, e.g. build_router({"anthropic": key}, "anthropic:claude-sonnet-5-5")."""
    return LLMRouter(api_keys, default, fallbacks)


def _jsonable(x):
    if isinstance(x, pd.DataFrame):
        return json.loads(x.head(40).to_json(orient="records", date_format="iso"))
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (pd.Timestamp, date)):
        return x.isoformat()
    return x


def _system_prompt(default: Period, data_min: date, data_max: date) -> str:
    return (
        "You are the analyst inside a cafe's sales dashboard. Answer the owner's question in plain, friendly language, "
        "2-4 sentences. You may ONLY use numbers returned by the provided tools; never estimate or invent figures. "
        f"Data covers {data_min} to {data_max}. If no dates are given, use the selected range {default.start} to "
        f"{default.end}. Month names without a year mean the most recent such month in the data. Mention the date "
        "range you used. Dayparts: Morning before 11am, Midday 11am-1pm, Afternoon 1pm-5pm, Evening 5pm on."
    )


def answer_with_llm(provider: LLMProvider, q: str, m: Metrics, default: Period, data_min: date, data_max: date,
                    history: list[dict]) -> Answer:
    """Let the model call approved metric functions (up to MAX_TOOL_ROUNDS rounds), then answer."""
    engine = f"{provider.label} ({provider.model})"
    system = _system_prompt(default, data_min, data_max)
    msgs = [{"role": h["role"], "text": h["content"]} for h in history[-HISTORY_TURNS:]] + [{"role": "user", "text": q}]
    calls, tables = [], []
    for _ in range(MAX_TOOL_ROUNDS):
        reply = provider.chat(system, msgs, tool_specs(), MAX_TOKENS)
        if not reply.wants_tools:
            return Answer(reply.text, calls, tables, engine=engine)
        msgs.append({"role": "assistant", "parts": reply.parts})
        results = []
        for tc in reply.tool_calls:
            if tc.input is None:
                results.append(ToolResult(tc.id, "error: the arguments weren't valid JSON; send a JSON object"))
                continue
            try:
                out = call(m, tc.name, **tc.input)
                calls.append(fmt_call(tc.name, **tc.input))
                if isinstance(out, pd.DataFrame) and not out.empty:
                    tables.append((tc.name.replace("_", " ").capitalize(), out))
                content = json.dumps(_jsonable(out), default=str)
            except Exception as e:  # noqa: BLE001
                content = f"error: {e}"
            results.append(ToolResult(tc.id, content))
        msgs.append({"role": "tool", "results": results})
    return Answer("I couldn't finish that within the allowed number of metric calls.", calls, tables, engine=engine)


def ask(q: str, m: Metrics, default: Period, data_min: date, data_max: date, window: int,
        history: list[dict] | None = None, router: LLMRouter | None = None, provider: str | None = None) -> Answer:
    """Answer with the first LLM the router can use (`provider` = "name:model" to ask for a specific one),
    falling back to the rule-based planner when none is configured or all of them fail."""
    if router is not None:
        try:
            return router.run(lambda p: answer_with_llm(p, q, m, default, data_min, data_max, history or []),
                              requested=provider)
        except LLMUnavailable as e:
            if e.errors:
                a = answer_rule_based(q, m, default, data_min, data_max, window)
                a.text += f"\n\n_({e}; answered with the built-in planner.)_"
                return a
    return answer_rule_based(q, m, default, data_min, data_max, window)


def log_question(client, business_id: str, question: str, answer: Answer, date_range: str = "") -> None:
    """Record a question and how it was answered in core.analyst_questions (any member may log their own)."""
    from models.repositories import analyst_log
    from models.schemas import AnalystQuestionRow
    analyst_log.add(client, AnalystQuestionRow(business_id=business_id, question=question, answer=answer.text,
                                               calls=answer.calls, date_range=date_range or answer.range_note,
                                               engine=answer.engine))
