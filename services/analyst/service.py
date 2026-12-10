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
from services.analysis import describe
from services.metrics import REGISTRY, Metrics, call, fmt_call, tool_specs
from utils.constants import METRIC_LABEL
from utils.dates import Period

MAX_TOOL_ROUNDS = 10  # multi-step analyses chain several tools (look, narrow down, test, compare)
MAX_TOKENS = 6000  # newer models think before answering, and the thinking counts against this
HISTORY_TURNS = 12  # earlier messages (6 exchanges) sent with each question, so follow-ups make sense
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


def _trace(name: str, args: dict) -> str:
    """How a call is listed under the answer: run_python as its title, then the code on the following lines."""
    if name == "run_python":
        return f"run_python(purpose={args.get('purpose', 'Custom analysis')})\n{args.get('code', '')}"
    return fmt_call(name, **args)


def _frames(out) -> list[pd.DataFrame]:
    """The non-empty tables in a tool result: the result itself, or the tables inside a dict result."""
    found = [out] if isinstance(out, pd.DataFrame) else [v for v in out.values() if isinstance(v, pd.DataFrame)] \
        if isinstance(out, dict) else []
    return [f for f in found if not f.empty]


def _table_title(name: str, args: dict, taken: list[str]) -> str:
    """A readable title for a metric call's table, e.g. "Net sales by week" rather than "Metric by"."""
    if name == "run_python":
        title = str(args.get("purpose") or "Custom analysis")
        return title if title not in taken else f"{title} ({len(taken) + 1})"
    metric = METRIC_LABEL.get(args.get("metric", ""), str(args.get("metric", "")).replace("_", " "))
    if name == "metric_by" and metric:
        title = f"{metric} by {str(args.get('by', '')).replace('_', ' ')}"
    else:
        title = name.replace("_", " ")
    title = title[:1].upper() + title[1:]
    if title in taken and args.get("start"):  # the same breakdown for another period: say which
        title += f" ({args['start']} to {args.get('end', '')})"
    return title


def _system_prompt(default: Period, data_min: date, data_max: date, about: str = "") -> str:
    return (
        "You are the analyst inside a cafe's sales dashboard, chatting with the owner. Talk like a sharp, friendly "
        "colleague who knows their numbers: plain words, no jargon, no filler. Explain why things happened, not just "
        "what, and when it helps, end with one practical takeaway or a suggestion of what to look at next. This is a "
        "conversation: use what was said earlier to understand follow-ups (\"what about weekends?\", \"and last "
        "year?\"), and if a question is genuinely ambiguous, ask one short clarifying question instead of guessing. "
        "Greetings and questions about what you can do need no tools. Match the length to the question: a sentence "
        "or two for a simple fact, a few short paragraphs at most for a 'why'. Light markdown (bold, short bullet "
        "lists) is fine.\n\n"
        "Numbers: use ONLY figures returned by the provided tools in this conversation; never estimate, invent or "
        "do outside research. If the tools can't answer something, say so plainly and suggest what they can show. "
        f"Data covers {data_min} to {data_max}. If no dates are given, use the selected range {default.start} to "
        f"{default.end}. Month names without a year mean the most recent such month in the data. Say which dates "
        "you used. Dayparts: Morning before 11am, Midday 11am-1pm, Afternoon 1pm-5pm, Evening 5pm on.\n\n"
        "Bigger questions (what drives sales, what to change, staffing, pricing, the menu, what sells together) "
        "need an analysis, not one lookup: decide what would answer it, then chain tools over several rounds, "
        "e.g. sales_drivers to see the weekly pattern, metric_cross for weekday x hour demand, correlations to "
        "test a hunch, menu_engineering and basket_pairs for the menu, price_scenario for a price change. Look "
        "at a result before choosing the next step. In the answer, say what you checked and how sure it is: "
        "correlation is not causation, small samples are shaky, and price_scenario figures rest on an "
        "elasticity assumption, so say which one. When no tool fits (cohorts, repeat customers, custom segments, "
        "regressions, clustering), write pandas code with run_python, using the exact column names below; "
        "return a small summary table or a few numbers, never rows of the data. You don't see the raw data, only "
        "the description below and what the tools return; use the exact item and category names listed.\n\n"
        f"What's in the data (no figures):\n{about}"
    )


def answer_with_llm(provider: LLMProvider, q: str, m: Metrics, default: Period, data_min: date, data_max: date,
                    history: list[dict]) -> Answer:
    """Let the model call approved metric functions (up to MAX_TOOL_ROUNDS rounds), then answer."""
    engine = f"{provider.label} ({provider.model})"
    system = _system_prompt(default, data_min, data_max, describe(m))
    msgs = [{"role": h["role"], "text": h["content"]} for h in history[-HISTORY_TURNS:]] + [{"role": "user", "text": q}]
    calls, tables = [], []
    for _ in range(MAX_TOOL_ROUNDS):
        reply = provider.chat(system, msgs, tool_specs(), MAX_TOKENS)
        if not reply.wants_tools:
            text = reply.text.strip() or ("The metrics are below, but the model stopped before writing an answer. "
                                          "Try asking again.")
            return Answer(text, calls, tables, engine=engine)
        msgs.append({"role": "assistant", "parts": reply.parts})
        results = []
        for tc in reply.tool_calls:
            if tc.input is None:
                results.append(ToolResult(tc.id, "error: the arguments weren't valid JSON; send a JSON object"))
                continue
            try:
                out = call(m, tc.name, **tc.input)
                calls.append(_trace(tc.name, tc.input))
                for frame in _frames(out):
                    tables.append((_table_title(tc.name, tc.input, [t for t, _ in tables]), frame))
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
