"""OpenAI (Chat Completions with function calling).

Written against the OpenAI-compatible Chat Completions API, so other compatible hosts can be added later by giving
a base_url; only OpenAI itself is registered for now.
"""

from __future__ import annotations

import json

from services.analyst.llm.base import LLMProvider, LLMReply, TextPart, ToolCall


def tools_to_wire(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                              "parameters": t["input_schema"]}} for t in tools]


def messages_to_wire(system: str, messages: list[dict]) -> list[dict]:
    out = [{"role": "system", "content": system}]
    for m in messages:
        if m["role"] == "tool":
            out += [{"role": "tool", "tool_call_id": r.call_id, "content": r.content} for r in m["results"]]
        elif "parts" in m:
            text = "".join(p.text for p in m["parts"] if isinstance(p, TextPart))
            calls = [p for p in m["parts"] if isinstance(p, ToolCall)]
            out.append({"role": "assistant", "content": text or None, "tool_calls": [
                {"id": c.id, "type": "function",
                 "function": {"name": c.name, "arguments": c.raw_arguments or json.dumps(c.input or {})}}
                for c in calls]})
        else:
            out.append({"role": m["role"], "content": m["text"]})
    return out


def reply_from_wire(resp) -> LLMReply:
    choice = resp.choices[0]
    msg = choice.message
    parts: list = [TextPart(msg.content)] if msg.content else []
    for tc in msg.tool_calls or []:
        raw = tc.function.arguments or "{}"
        try:
            args = json.loads(raw)
            args = args if isinstance(args, dict) else None
        except json.JSONDecodeError:
            args = None  # reported back to the model as an error instead of crashing
        parts.append(ToolCall(tc.id, tc.function.name, args, raw_arguments=raw))
    return LLMReply(parts, wants_tools=bool(msg.tool_calls) or choice.finish_reason == "tool_calls")


class OpenAIProvider(LLMProvider):
    name, label, package = "openai", "OpenAI", "openai"
    base_url: str | None = None  # None = api.openai.com

    def chat(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> LLMReply:
        import openai

        client = openai.OpenAI(api_key=self.api_key, base_url=self.base_url)
        resp = client.chat.completions.create(model=self.model, messages=messages_to_wire(system, messages),
                                              tools=tools_to_wire(tools), max_completion_tokens=max_tokens)
        return reply_from_wire(resp)
