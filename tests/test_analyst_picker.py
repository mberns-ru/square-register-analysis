"""The model picker in the analyst panel: shown only when more than one model can run, and it decides who answers."""

from __future__ import annotations

import sys

import pytest
from streamlit.testing.v1 import AppTest

from tests.test_analyst_llm import FakeAnthropic, text
from tests.test_analyst_openai import FakeOpenAI, oa_reply
from tests.test_app_smoke import APP, TIMEOUT, open_analyst


@pytest.fixture
def app_with_data(monkeypatch, data_dir):
    import services.ingestion as ingestion
    for k in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_MODEL", "OPENAI_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(ingestion, "DATA_DIR", data_dir)
    return monkeypatch


def test_no_picker_without_keys(app_with_data):
    at = open_analyst(AppTest.from_file(APP, default_timeout=TIMEOUT).run())
    assert not at.exception and not [s for s in at.selectbox if s.key == "analyst_model"]


def test_picker_chooses_who_answers(app_with_data):
    mp = app_with_data
    mp.setenv("ANTHROPIC_API_KEY", "sk-a")
    mp.setenv("OPENAI_API_KEY", "sk-o")
    mp.setitem(sys.modules, "anthropic", FakeAnthropic([("end_turn", [text("from Claude")])]).module)
    mp.setitem(sys.modules, "openai", FakeOpenAI([oa_reply("from OpenAI")]).module)
    import config
    at = open_analyst(AppTest.from_file(APP, default_timeout=TIMEOUT).run())
    picker = at.selectbox(key="analyst_model")
    assert picker.options[0].startswith("Claude") and len(picker.options) == 1 + len(config.get_settings().llm_choices)
    openai_route = next(r for r in config.get_settings().llm_choices if r.startswith("openai:"))
    picker.set_value(openai_route).run()
    at.chat_input(key="analyst_input").set_value("How was July?").run()
    assert not at.exception, [e.value for e in at.exception]
    answer = at.session_state.analyst_log[-1][2]
    assert answer.text == "from OpenAI" and answer.engine == f"OpenAI ({openai_route.split(':', 1)[1]})"
