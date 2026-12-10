"""Settings: defaults, environment variables, the secrets file, list formats and clear errors for bad values."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

import config

KEYS = ["SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_KEY", "LLM_DEFAULT", "LLM_FALLBACKS", "LLM_CHOICES",
        "FORECAST_DEFAULT", "LOG_LEVEL", "CORS_ORIGINS", "MAX_UPLOAD_MB", "API_URL", "DEFAULT_LANGUAGE", "OPENAI_API_KEY"]


@pytest.fixture
def clean(monkeypatch, tmp_path):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DATABASED_SECRETS_FILE", str(tmp_path / "missing.toml"))
    return monkeypatch


def test_defaults(clean):
    s = config.get_settings()
    assert s.supabase_url is None and s.api_url is None and s.forecast_default == "gradient_boosting"
    assert s.llm_default.startswith("anthropic:") and s.log_level == "INFO" and s.max_receipt_mb == 10


def test_environment_wins_over_the_secrets_file(clean, tmp_path):
    f = tmp_path / "secrets.toml"
    f.write_text('SUPABASE_URL = "https://from-file.supabase.co"\nSUPABASE_ANON_KEY = "sb_publishable_file"\n'
                 'OPENAI_API_KEY = "sk-file"\n')
    clean.setenv("DATABASED_SECRETS_FILE", str(f))
    s = config.get_settings()
    assert (s.supabase_url, s.supabase_anon_key, s.lookup("OPENAI_API_KEY")) == \
        ("https://from-file.supabase.co", "sb_publishable_file", "sk-file")
    clean.setenv("SUPABASE_URL", "https://from-env.supabase.co")
    assert config.get_settings().supabase_url == "https://from-env.supabase.co"


def test_legacy_key_name_and_empty_values(clean):
    clean.setenv("SUPABASE_KEY", "sb_publishable_legacy")
    clean.setenv("API_URL", "")  # empty counts as unset
    s = config.get_settings()
    assert s.supabase_anon_key == "sb_publishable_legacy" and s.api_url is None


@pytest.mark.parametrize("raw", ['anthropic:a,openai:b', '["anthropic:a", "openai:b"]', ' anthropic:a , openai:b '])
def test_lists_accept_commas_or_json(clean, raw):
    clean.setenv("LLM_FALLBACKS", raw)
    assert config.get_settings().llm_fallbacks == ["anthropic:a", "openai:b"]


@pytest.mark.parametrize("name, value, msg", [
    ("LLM_DEFAULT", "claude", "provider:model"), ("LLM_CHOICES", "openai", "provider:model"),
    ("FORECAST_DEFAULT", "prophet", "FORECAST_DEFAULT must be one of"), ("LOG_LEVEL", "LOUD", "log_level"),
    ("MAX_UPLOAD_MB", "0", "max_upload_mb"), ("DEFAULT_LANGUAGE", "xx", "default_language"),
])
def test_bad_values_fail_clearly(clean, name, value, msg):
    clean.setenv(name, value)
    with pytest.raises(ValidationError, match=msg):
        config.get_settings()


def test_log_level_is_case_insensitive(clean):
    clean.setenv("LOG_LEVEL", "debug")
    assert config.get_settings().log_level == "DEBUG"
