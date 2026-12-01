"""Provider-neutral chat-with-tools interface for the AI analyst.

The analyst's tool-use loop (services/analyst/service.py) speaks only these types; each provider module converts
them to and from its own API. Conversation messages are plain dicts:

    {"role": "user", "text": str}
    {"role": "assistant", "text": str}                         # earlier answers (history)
    {"role": "assistant", "parts": [TextPart | ToolCall, ...]}  # a reply that asked for tools, in reply order
    {"role": "tool", "results": [ToolResult, ...]}              # what the approved functions returned
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class TextPart:
    text: str


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict | None             # None when the model's arguments weren't valid JSON
    raw_arguments: str | None = None  # the arguments exactly as the model sent them (OpenAI sends JSON text)


@dataclass
class ToolResult:
    call_id: str
    content: str


@dataclass
class LLMReply:
    parts: list[TextPart | ToolCall] = field(default_factory=list)
    wants_tools: bool = False  # the model stopped to have tools run (vs. a final answer)

    @property
    def text(self) -> str:
        return "".join(p.text for p in self.parts if isinstance(p, TextPart))

    @property
    def tool_calls(self) -> list[ToolCall]:
        return [p for p in self.parts if isinstance(p, ToolCall)]


class LLMProvider(ABC):
    name: str = ""     # registry key, e.g. "anthropic"
    label: str = ""    # shown to users, e.g. "Claude"
    package: str = ""  # Python package the provider needs

    def __init__(self, api_key: str, model: str):
        self.api_key, self.model = api_key, model

    @classmethod
    def installed(cls) -> bool:
        try:
            __import__(cls.package)
        except ImportError:
            return False
        return True

    @abstractmethod
    def chat(self, system: str, messages: list[dict], tools: list[dict], max_tokens: int) -> LLMReply:
        """One model turn. `tools` are {name, description, input_schema} dicts (services.metrics.tool_specs())."""

    def __repr__(self) -> str:
        return f"{type(self).__name__}(model={self.model!r})"
