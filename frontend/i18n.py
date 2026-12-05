"""The app's language.

t("Net sales") returns the text in the session's language. English text is the key; each other language is a file in
frontend/translations/ mapping that text to its translation, and anything missing stays English. The language comes
from ?lang=<code> in the address, the Settings page, or DEFAULT_LANGUAGE. Money is formatted with the language's
conventions (Babel); amounts stay in US dollars.

To add a language: add its code to config.LANGUAGES, a row to LANGUAGES and LOCALES below, and a translations file.
"""

from __future__ import annotations

import importlib

import streamlit as st

from config import LANGUAGES as CODES

# Code -> name in that language, in the order the Settings picker lists them
LANGUAGES = {
    "en": "English",
    "es": "Español",
    "fr": "Français",
    "de": "Deutsch",
    "pt": "Português (Brasil)",
    "hi": "हिन्दी",
    "zh": "中文（简体）",
    "ja": "日本語",
    "ko": "한국어",
}
# Babel locale for money. Amounts are US dollars, so Spanish follows US Spanish ($1,234.56).
LOCALES = {"en": "en_US", "es": "es_US", "fr": "fr_FR", "de": "de_DE", "pt": "pt_BR", "hi": "hi_IN",
           "zh": "zh_Hans_CN", "ja": "ja_JP", "ko": "ko_KR"}
assert set(LANGUAGES) == set(LOCALES) == set(CODES), "config.LANGUAGES, LANGUAGES and LOCALES must list the same codes"

# Language code -> {English text: translation}
CATALOG: dict[str, dict[str, str]] = {
    code: importlib.import_module(f"frontend.translations.{code}").STRINGS for code in LANGUAGES if code != "en"
}


def lang() -> str:
    try:
        chosen = st.session_state.get("lang")
    except Exception:  # noqa: BLE001  (outside a Streamlit run)
        chosen = None
    if chosen in LANGUAGES:
        return chosen
    import config
    return config.get_settings().default_language


def set_lang(code: str) -> None:
    if code in LANGUAGES:
        st.session_state.lang = code


def apply_query_param() -> None:
    """?lang=<code> in the address (e.g. ?lang=es) picks the language (bookmarkable)."""
    try:
        code = st.query_params.get("lang")
    except Exception:  # noqa: BLE001
        return
    if code in LANGUAGES and "lang" not in st.session_state:
        st.session_state.lang = code


def t(text: str) -> str:
    code = lang()
    if code == "en":
        return text
    return CATALOG.get(code, {}).get(text, text)


def money(x, decimals: int = 0) -> str:
    """Dollars in the session's language: $1,235 / 1 235 $US / US$1,235 / 1.235 $ ..."""
    from utils.money import format_money
    code = lang()
    if code == "en" or x is None:
        return format_money(x, decimals)
    from babel import Locale
    from babel.numbers import format_currency
    loc = LOCALES[code]
    pattern = Locale.parse(loc).currency_formats["standard"].pattern
    if decimals == 0:
        pattern = pattern.replace(".00", "")
    return format_currency(round(float(x), decimals), "USD", format=pattern, locale=loc, currency_digits=False)
