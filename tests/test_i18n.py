"""Every language: the catalog is complete, every page renders in each language, money follows the locale, and
French-format Square exports load to the same numbers as English ones."""

from __future__ import annotations

import ast
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import config
from frontend import i18n
from tests.test_app_smoke import ROOT, TIMEOUT, _page_script

PAGES = ["overview", "items", "expenses", "refunds", "forecast", "seasonality", "reports", "settings"]
OTHER = [c for c in i18n.LANGUAGES if c != "en"]

# Characters a translation must contain (Japanese: kana or kanji), so a file still in English or the wrong script is caught
SCRIPT = {"zh": ("\u4e00", "\u9fff"), "ja": ("\u3040", "\u9fff"), "ko": ("\uac00", "\ud7a3"), "hi": ("\u0900", "\u097f")}


def _t_literals() -> set[str]:
    out = set()
    for f in (ROOT / "frontend").rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "t" and node.args \
                    and isinstance(node.args[0], ast.Constant):
                out.add(node.args[0].value)
    return out


def test_languages_agree_everywhere():
    assert list(i18n.LANGUAGES) == list(config.LANGUAGES) and set(i18n.LOCALES) == set(config.LANGUAGES)
    assert set(i18n.CATALOG) == set(OTHER)


@pytest.mark.parametrize("code", OTHER)
def test_every_translated_string_is_in_the_catalog(code):
    used = _t_literals()
    assert len(used) > 150
    strings = i18n.CATALOG[code]
    assert used - set(strings) == set(), "missing"
    assert set(strings) - used == set(), "no longer used by the app"
    for en, text in strings.items():
        assert text.strip(), en
        assert text.startswith("**") == en.startswith("**"), en  # markdown kept
        if code in SCRIPT:
            lo, hi = SCRIPT[code]
            assert any(lo <= ch <= hi for ch in text) or en.startswith("**"), (en, text)


@pytest.mark.parametrize("code, expected", [("en", "Net sales"), ("es", "Ventas netas"), ("fr", "Ventes nettes"),
                                            ("de", "Nettoumsatz"), ("pt", "Vendas líquidas"), ("hi", "शुद्ध बिक्री"),
                                            ("zh", "净销售额"), ("ja", "純売上"), ("ko", "순매출")])
def test_t(monkeypatch, code, expected):
    monkeypatch.setattr(i18n, "lang", lambda: code)
    assert i18n.t("Net sales") == expected
    assert i18n.t("Not in the catalog") == "Not in the catalog"


@pytest.mark.parametrize("code, d0, d2", [("en", "$1,235", "$1,234.56"),
                                          ("es", "$1,235", "$1,234.56"),
                                          ("fr", "1\u202f235\xa0$US", "1\u202f234,56\xa0$US"),
                                          ("de", "1.235\xa0$", "1.234,56\xa0$"),
                                          ("pt", "US$\xa01.235", "US$\xa01.234,56"),
                                          ("hi", "$1,235", "$1,234.56"),
                                          ("zh", "US$1,235", "US$1,234.56"),
                                          ("ja", "$1,235", "$1,234.56"),
                                          ("ko", "US$1,235", "US$1,234.56")])
def test_money_by_language(monkeypatch, code, d0, d2):
    monkeypatch.setattr(i18n, "lang", lambda: code)
    assert (i18n.money(1234.56), i18n.money(1234.56, 2)) == (d0, d2)
    assert i18n.money(None) == "–"


def test_hindi_groups_by_lakh(monkeypatch):
    monkeypatch.setattr(i18n, "lang", lambda: "hi")
    assert i18n.money(1234567) == "$12,34,567"


@pytest.mark.parametrize("code", OTHER)
@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_in_each_language(data_dir, page, code):
    at = AppTest.from_function(_page_script, args=(page, str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
    at.session_state["lang"] = code
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    title = {"overview": "Dashboard", "items": "Item performance", "expenses": "Expenses", "refunds": "Refunds",
             "forecast": "Forecast", "seasonality": "Seasonality", "reports": "Reports", "settings": "Settings"}[page]
    translated = i18n.CATALOG[code][title]
    assert any(f"<h1>{translated}</h1>" in m.value.replace("&#x27;", "'") for m in at.markdown), translated


def test_settings_language_picker_switches_the_app(data_dir):
    at = AppTest.from_function(_page_script, args=("settings", str(data_dir), str(ROOT)), default_timeout=TIMEOUT).run()
    at.selectbox(key="lang_pick").select("fr").run()
    assert at.session_state["lang"] == "fr"
    assert any("<h1>Paramètres</h1>" in m.value for m in at.markdown)


# French Square exports ----------------------------------------------------------------------------------
ENGLISH_TO_FRENCH = {"Date": "Date", "Time": "Heure", "Gross Sales": "Ventes brutes", "Discounts": "Remises",
                     "Service Charges": "Frais de service", "Net Sales": "Ventes nettes",
                     "Gift Card Sales": "Ventes de cartes-cadeaux", "Tax": "Taxe", "Tip": "Pourboire",
                     "Partial Refunds": "Remboursements partiels", "Total Collected": "Total encaissé",
                     "Source": "Source", "Card": "Carte", "Cash": "Espèces", "Square Gift Card": "Carte-cadeau Square",
                     "Other Tender": "Autre moyen de paiement", "Fees": "Frais", "Net Total": "Total net",
                     "Transaction ID": "ID de transaction", "Payment ID": "ID de paiement",
                     "Staff Name": "Nom du membre de l’équipe", "Event Type": "Type d'événement",
                     "Location": "Emplacement", "Dining Option": "Option de restauration", "Customer ID": "ID du client",
                     "Deposit ID": "ID de dépôt", "Refund Reason": "Motif du remboursement",
                     "Transaction Status": "Statut de la transaction", "Cash App": "Cash App", "Channel": "Canal",
                     "Category": "Catégorie", "Item": "Article", "Qty": "Qté", "Price Point Name": "Nom du point de prix"}


def _to_french(path: Path) -> bytes:
    from tests.fixtures.square_fixtures import money
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    for col in df.columns:
        if df[col].str.startswith(("$", "-$")).any():  # "$1,234.50" -> "1 234,50 $US", "-$3.00" -> "−3,00 $US"
            vals = df[col].map(lambda v: float(v.replace("$", "").replace(",", "")) if v else 0.0)
            df[col] = vals.map(lambda x: ("−" if x < 0 else "") + f"{abs(x):,.2f}".replace(",", " ")
                               .replace(".", ",") + "\xa0$US")
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce").dt.strftime("%d/%m/%Y").fillna("pas une date")
    if "Event Type" in df:
        df["Event Type"] = df["Event Type"].map({"Payment": "Paiement", "Refund": "Remboursement"})
    if "Transaction Status" in df:
        df["Transaction Status"] = df["Transaction Status"].map({"Complete": "Terminée", "Voided": "Annulée"})
    assert money(1.0) == "$1.00"  # the fixture format this conversion starts from
    return df.rename(columns=ENGLISH_TO_FRENCH).to_csv(index=False).encode()


def test_french_exports_load_to_the_same_numbers(data_dir):
    from services.ingestion import load_dataset
    pick = lambda kind: [p for p in sorted((data_dir / kind).glob("*.csv")) if "2026-0" in p.name and "(1)" not in p.name]  # noqa: E731
    en = load_dataset([(p.name, p) for p in pick("transactions")], [(p.name, p) for p in pick("items")])
    fr = load_dataset([(p.name, _to_french(p)) for p in pick("transactions")],
                      [(p.name, _to_french(p)) for p in pick("items")])
    pd.testing.assert_frame_equal(fr["daily"], en["daily"])
    for kind in ("tx", "items"):
        a, b = fr[kind].reset_index(drop=True), en[kind].reset_index(drop=True)
        assert list(a.columns) == list(b.columns) and len(a) == len(b)
        num = a.select_dtypes("number").columns
        pd.testing.assert_frame_equal(a[num], b[num])
        assert a["Event Type"].tolist() == b["Event Type"].tolist() if "Event Type" in a else True
    assert (fr["tx_report"].voided, fr["tx_report"].rows_kept) == (en["tx_report"].voided, en["tx_report"].rows_kept)


@pytest.mark.parametrize("raw, value", [("1 234,50\xa0$US", 1234.5), ("1.234,50 €", 1234.5), ("−3,00 €", -3.0),
                                        ("(12,5)", -12.5), ("$1,234.50", 1234.5), ("$1,234", 1234.0), ("12", 12.0)])
def test_parse_money_formats(raw, value):
    from utils.money import parse_money
    assert parse_money(pd.Series([raw])).iloc[0] == value
