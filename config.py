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
# Extra models people may pick per question in the analyst panel (and the API's "provider"). Only these, the default
# and the fallbacks can be requested, and only those whose provider has a key (ANTHROPIC_API_KEY, OPENAI_API_KEY).
# TODO: check the OpenAI model name against your OpenAI account before relying on it.
LLM_CHOICES: list[str] = ["anthropic:claude-haiku-5-5", "openai:gpt-4o-mini"]

# Logging ------------------------------------------------------------------------------------------------
LOG_LEVEL = "INFO"  # TODO: load from settings

# Forecasting ----------------------------------------------------------------------------------------------
# The Forecast page's default model (one of services/ml/registry.py FORECASTERS); people can switch on the page.
FORECAST_DEFAULT = "seasonal_blend"  # TODO: load from settings

# Database: SUPABASE_URL / SUPABASE_ANON_KEY are still read from env or .streamlit/secrets.toml by
# frontend/session.py. TODO: move here with the other settings.

# API (main.py) --------------------------------------------------------------------------------------------
# TODO: load from settings. SUPABASE_URL / SUPABASE_ANON_KEY environment variables take precedence over these.
SUPABASE_URL: str | None = None
SUPABASE_ANON_KEY: str | None = None
CORS_ORIGINS = ["http://localhost:8501", "http://localhost:3000"]  # browsers allowed to call the API
DATASET_CACHE_SECONDS = 300  # how long a business's loaded data is reused between requests
MAX_UPLOAD_MB = 50           # per request
DEFAULT_RANGE_DAYS = 90      # date range when a request doesn't give start/end (as the app's default)
