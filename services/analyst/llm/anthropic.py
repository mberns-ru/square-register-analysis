"""Claude (Anthropic Messages API with tool use)."""

from __future__ import annotations

from services.analyst.llm.base import LLMProvider, LLMReply, TextPart, ToolCall


def _to_wire(msg: dict) -> dict:
    if msg["role"] == "tool":
        return {"role": "user", "content": [{"type": "tool_result", "tool_use_id": r.call_id, "content": r.content}
                                            for r in msg["results"]]}
    if "parts" in msg:
        return {"role": "assistant", "content": [
            {"type": "text", "text": p.text} if isinstance(p, TextPart) else
            {"type": "tool_use", "id": p.id, "name": p.name, "input": p.input} for p in msg["parts"]]}
    return {"role": msg["role"], "content": msg["text"]}


def _from_wire(resp) -> LLMReply:
    parts = []
    for b in resp.content:
        if b.type == "text":
            parts.append(TextPart(b.text))
        elif b.type == "tool_use":
            parts.append(ToolCall(b.id, b.name, b.input))
    return LLMReply(parts, wants_tools=resp.stop_reason == "tool_use")


class AnthropicProvider(LLMProvider):
    name, label, package = "anthropic", "Claude", "anthropic"

    def chat(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> LLMReply:
        import anthropic

        client = anthropic.Anthropic(api_key=self.api_key)
        resp = client.messages.create(model=self.model, max_tokens=max_tokens, system=system, tools=tools,
                                      messages=[_to_wire(m) for m in messages])
        return _from_wire(resp)

