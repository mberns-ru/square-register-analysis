"""Choosing which LLM answers, with fallbacks.

Routes are "<provider>:<model>" strings, e.g. "anthropic:claude-sonnet-5-5". For each question the router tries,
in order: the route the request asked for (if any), the default route, then the fallback routes. A route is
skipped when its provider is unknown, its package isn't installed or it has no API key. If every usable route
fails, LLMUnavailable carries each error and the analyst answers with its rule-based planner instead.
"""

from __future__ import annotations

import re
from typing import Callable, TypeVar

from services.analyst.llm.anthropic import AnthropicProvider
from services.analyst.llm.base import LLMProvider
from services.analyst.llm.openai_compat import OpenAIProvider

PROVIDERS: dict[str, type[LLMProvider]] = {AnthropicProvider.name: AnthropicProvider, OpenAIProvider.name: OpenAIProvider}
# Where each provider's API key and model override are read from (environment or secrets)
KEY_SETTINGS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
MODEL_SETTINGS = {"anthropic": "ANTHROPIC_MODEL", "openai": "OPENAI_MODEL"}

T = TypeVar("T")


class LLMUnavailable(Exception):
    def __init__(self, errors: list[tuple[LLMProvider, Exception]]):
        self.errors = errors
        super().__init__("; ".join(f"{p.label} was unavailable: {e}" for p, e in errors))


_CLAUDE = re.compile(r"claude-(opus|sonnet|haiku|fable)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?$")
_CLAUDE_OLD = re.compile(r"claude-(\d+)(?:-(\d+))?-(opus|sonnet|haiku)(?:-\d{8}|-latest)?$")
_GPT = re.compile(r"gpt-([\w.]+?)(?:-(mini|nano|turbo))?(?:-\d{4}-\d{2}-\d{2})?$")


def model_name(provider: str, model: str) -> str:
    """A model's name as people know it ('claude-sonnet-5-5' -> 'Claude Sonnet 5.5', 'gpt-4o-mini' ->
    'GPT-4o mini'); models it doesn't recognise keep their ID, after the provider's name."""
    if m := _CLAUDE.match(model):
        return f"Claude {m[1].title()} {m[2]}{'.' + m[3] if m[3] else ''}"
    if m := _CLAUDE_OLD.match(model):
        return f"Claude {m[1]}{'.' + m[2] if m[2] else ''} {m[3].title()}"
    if m := _GPT.match(model):
        return f"GPT-{m[1]}{' ' + m[2] if m[2] else ''}"
    cls = PROVIDERS.get(provider)
    return f"{cls.label if cls else provider} · {model}"


def engine_name(engine: str) -> str:
    """An answer's engine for display: 'Claude (claude-sonnet-5-5)' -> 'Claude Sonnet 5.5'."""
    label, sep, model = engine.rpartition(" (")
    if not sep or not model.endswith(")"):
        return engine
    provider = next((p for p, cls in PROVIDERS.items() if cls.label == label), label.lower())
    return model_name(provider, model[:-1])


def parse_route(route: str) -> tuple[str, str]:
    provider, sep, model = route.partition(":")
    if not sep or not provider or not model:
        raise ValueError(f"LLM route must look like 'provider:model', got {route!r}")
    return provider, model


class LLMRouter:
    def __init__(self, api_keys: dict[str, str | None], default: str, fallbacks: list[str] | tuple = (),
                 choices: list[str] | tuple = ()):
        self.api_keys, self.default, self.fallbacks = dict(api_keys), default, list(fallbacks)
        self.choices = list(choices)  # extra routes users may pick per question
        for r in [default, *self.fallbacks, *self.choices]:
            parse_route(r)  # fail fast on a malformed setting

    def _usable(self, route: str) -> bool:
        provider, _ = parse_route(route)
        cls = PROVIDERS.get(provider)
        return cls is not None and bool(self.api_keys.get(provider)) and cls.installed()

    def options(self) -> list[tuple[str, str]]:
        """(route, label) for every configured route that can run now: what users may pick per question."""
        out, seen = [], set()
        for r in [self.default, *self.fallbacks, *self.choices]:
            if r not in seen and self._usable(r):
                seen.add(r)
                p, m = parse_route(r)
                out.append((r, model_name(p, m)))
        return out

    def allowed(self, route: str) -> bool:
        """Only configured routes may be requested (so callers can't run arbitrary models on the app's key)."""
        return route in {r for r, _ in self.options()}

    def candidates(self, requested: str | None = None) -> list[LLMProvider]:
        """Usable providers in the order they will be tried (a requested route first, if it's allowed)."""
        out, seen = [], set()
        for route in [requested if requested and self.allowed(requested) else None, self.default, *self.fallbacks]:
            if not route or route in seen:
                continue
            seen.add(route)
            provider, model = parse_route(route)
            cls, key = PROVIDERS.get(provider), self.api_keys.get(provider)
            if cls is None or not key or not cls.installed():
                continue
            out.append(cls(key, model))
        return out

    def run(self, fn: Callable[[LLMProvider], T], requested: str | None = None) -> T:
        """fn(provider) with each candidate until one succeeds. Raises LLMUnavailable (empty if none usable)."""
        errors = []
        for p in self.candidates(requested):
            try:
                return fn(p)
            except Exception as e:  # noqa: BLE001
                errors.append((p, e))
        raise LLMUnavailable(errors)


def from_settings(setting: Callable[[str], str | None], default: str, fallbacks: list[str] | tuple = (),
                  choices: list[str] | tuple = ()) -> LLMRouter:
    """The router the app and the API use: keys read with `setting` (env, secrets, ...), and the default route's
    model replaced by e.g. ANTHROPIC_MODEL / OPENAI_MODEL when set."""
    provider, _ = parse_route(default)
    override = setting(MODEL_SETTINGS[provider]) if provider in MODEL_SETTINGS else None
    if override:
        default = f"{provider}:{override}"
    return LLMRouter({p: setting(k) for p, k in KEY_SETTINGS.items()}, default, fallbacks, choices)
