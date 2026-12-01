"""Choosing which LLM answers, with fallbacks.

Routes are "<provider>:<model>" strings, e.g. "anthropic:claude-sonnet-5-5". For each question the router tries,
in order: the route the request asked for (if any), the default route, then the fallback routes. A route is
skipped when its provider is unknown, its package isn't installed or it has no API key. If every usable route
fails, LLMUnavailable carries each error and the analyst answers with its rule-based planner instead.
"""

from __future__ import annotations

from typing import Callable, TypeVar

from services.analyst.llm.anthropic import AnthropicProvider
from services.analyst.llm.base import LLMProvider

PROVIDERS: dict[str, type[LLMProvider]] = {AnthropicProvider.name: AnthropicProvider}

T = TypeVar("T")


class LLMUnavailable(Exception):
    def __init__(self, errors: list[tuple[LLMProvider, Exception]]):
        self.errors = errors
        super().__init__("; ".join(f"{p.label} was unavailable: {e}" for p, e in errors))


def parse_route(route: str) -> tuple[str, str]:
    provider, sep, model = route.partition(":")
    if not sep or not provider or not model:
        raise ValueError(f"LLM route must look like 'provider:model', got {route!r}")
    return provider, model


class LLMRouter:
    def __init__(self, api_keys: dict[str, str | None], default: str, fallbacks: list[str] | tuple = ()):
        self.api_keys, self.default, self.fallbacks = dict(api_keys), default, list(fallbacks)
        for r in [default, *self.fallbacks]:
            parse_route(r)  # fail fast on a malformed setting

    def candidates(self, requested: str | None = None) -> list[LLMProvider]:
        """Usable providers in the order they will be tried."""
        out, seen = [], set()
        for route in [requested, self.default, *self.fallbacks]:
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
