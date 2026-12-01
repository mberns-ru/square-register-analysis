"""App settings.

PLACEHOLDERS: these are fixed defaults for now. Loading them from environment variables / secrets (and adding
the database and API settings) comes later; until then, edit the values here.
"""

from __future__ import annotations

# AI analyst: which LLM plans the metric calls ----------------------------------------------------------
# Routes are "<provider>:<model>". The default is tried first, then each fallback in order; a route is skipped
# when its provider has no API key. If none works, the analyst uses its built-in rule-based planner.
# TODO: load from settings. ANTHROPIC_MODEL (env or secrets) still overrides the Anthropic model for now.
LLM_DEFAULT = "anthropic:claude-sonnet-5-5"
LLM_FALLBACKS: list[str] = []  # e.g. ["anthropic:claude-haiku-5-5"]

# Logging ------------------------------------------------------------------------------------------------
LOG_LEVEL = "INFO"  # TODO: load from settings

# Database: SUPABASE_URL / SUPABASE_ANON_KEY are still read from env or .streamlit/secrets.toml by
# frontend/session.py. TODO: move here with the other settings.
