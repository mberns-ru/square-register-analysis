"""App settings, shared by the Streamlit app and the API.

Each setting is read from, in order of precedence:
  1. an environment variable of the same name in upper case (e.g. SUPABASE_URL, LLM_DEFAULT);
  2. .streamlit/secrets.toml (git-ignored; DATABASED_SECRETS_FILE points elsewhere). Streamlit Community Cloud also
     exposes its Secrets as environment variables, so the hosted app needs nothing extra;
  3. the defaults below.
Lists accept JSON (["a", "b"]) or commas (a,b). Invalid values stop the app at start-up with a clear message.

    from config import get_settings
    get_settings().llm_default
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import (BaseSettings, NoDecode, PydanticBaseSettingsSource, SettingsConfigDict,
                               TomlConfigSettingsSource)

ROOT = Path(__file__).resolve().parent
LANGUAGES = ("en", "es", "fr", "de", "pt", "hi", "zh", "ja", "ko")  # see frontend/i18n.py


def secrets_file() -> Path:
    return Path(os.environ.get("DATABASED_SECRETS_FILE") or ROOT / ".streamlit" / "secrets.toml")


RouteList = Annotated[list[str], NoDecode]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", env_ignore_empty=True, case_sensitive=False)

    # Accounts and database (Supabase). Without both, the app runs in local mode and the API answers 503.
    supabase_url: str | None = None
    supabase_anon_key: str | None = Field(None, validation_alias=AliasChoices("supabase_anon_key", "supabase_key"))
    # Secret (service_role) key: used ONLY by models/auth_admin.py to create accounts that an organisation owner or
    # admin asks for, after the database has confirmed their role. Never for reading or writing data. Optional:
    # without it, owners can only add people who already have an account.
    supabase_service_role_key: SecretStr | None = Field(
        None, validation_alias=AliasChoices("supabase_service_role_key", "supabase_secret_key"))

    # AI analyst: routes are "<provider>:<model>". The default is tried first, then each fallback; LLM_CHOICES may
    # also be picked per question. A route is skipped when its provider has no key.
    anthropic_api_key: str | None = None
    anthropic_model: str | None = None  # replaces the model of an anthropic default route
    openai_api_key: str | None = None
    openai_model: str | None = None     # replaces the model of an openai default route
    llm_default: str = "anthropic:claude-haiku-5-5"  # fast and inexpensive; the others can be picked per question
    llm_fallbacks: RouteList = []
    llm_choices: RouteList = ["anthropic:claude-sonnet-5-5", "openai:gpt-4o-mini"]  # check the OpenAI model name

    # Forecasting
    forecast_default: str = "gradient_boosting"  # one of services/ml/registry.py FORECASTERS
    events_file: str | None = None  # CSV of local events, closures and exact term dates (utils/academic_calendar.py)

    # API
    api_url: str | None = None  # set to make the Streamlit app work through the API (e.g. http://127.0.0.1:8000)
    cors_origins: RouteList = ["http://localhost:8501", "http://localhost:3000"]
    dataset_cache_seconds: int = Field(300, ge=0)
    max_upload_mb: int = Field(50, gt=0)
    default_range_days: int = Field(90, ge=7, le=3650)

    # Receipts (Supabase Storage)
    receipts_bucket: str = "receipts"
    max_receipt_mb: int = Field(10, gt=0, le=50)

    # Language and logging
    default_language: Literal["en", "es", "fr", "de", "pt", "hi", "zh", "ja", "ko"] = "en"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @classmethod
    def settings_customise_sources(cls, settings_cls: type[BaseSettings], init_settings: PydanticBaseSettingsSource,
                                   env_settings: PydanticBaseSettingsSource, dotenv_settings: PydanticBaseSettingsSource,
                                   file_secret_settings: PydanticBaseSettingsSource):
        sources = [init_settings, env_settings]
        if secrets_file().is_file():
            sources.append(TomlConfigSettingsSource(settings_cls, toml_file=secrets_file()))
        return tuple(sources)

    @field_validator("llm_fallbacks", "llm_choices", "cors_origins", mode="before")
    @classmethod
    def _split(cls, v):
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("["):
                import json
                return json.loads(v)
            return [p.strip() for p in v.split(",") if p.strip()]
        return v

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper(cls, v):
        return v.upper() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _check(self):
        from services.analyst.llm.router import parse_route
        from services.ml.registry import FORECASTERS
        for r in [self.llm_default, *self.llm_fallbacks, *self.llm_choices]:
            parse_route(r)  # raises with the expected format
        if self.forecast_default not in FORECASTERS:
            raise ValueError(f"FORECAST_DEFAULT must be one of {sorted(FORECASTERS)}, got {self.forecast_default!r}")
        return self

    def lookup(self, name: str) -> str | None:
        """A setting by its environment-variable name, e.g. lookup("OPENAI_API_KEY")."""
        return getattr(self, name.lower(), None)


def get_settings() -> Settings:
    """Current settings (read fresh, so changed environment variables apply without a restart)."""
    return Settings()
