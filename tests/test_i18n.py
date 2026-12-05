"""French and Simplified Chinese: the catalog is complete, every page renders in each language, money follows the
locale, and French-format Square exports load to the same numbers as English ones."""

from __future__ import annotations

import ast
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from frontend import i18n
from tests.test_app_smoke import ROOT, TIMEOUT, _page_script

PAGES = ["overview", "items", "expenses", "refunds", "forecast", "seasonality", "reports", "settings"]


def _t_literals() -> set[str]:
    out = set()
    for f in (ROOT / "frontend").rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "t" and node.args \
                    and isinstance(node.args[0], ast.Constant):
                out.add(node.args[0].value)
    return out


def test_every_translated_string_is_in_the_catalog_in_both_languages():
    used = _t_literals()
    assert len(used) > 150
    assert used - set(i18n.CATALOG) == set()
    for en, (fr, zh) in i18n.CATALOG.items():
        assert fr.strip() and zh.strip(), en
        assert any("一" <= ch <= "鿿" for ch in zh) or zh.startswith("**"), (en, zh)  # really Chinese


@pytest.mark.parametrize("code, expected", [("en", "Net sales"), ("fr", "Ventes nettes"), ("zh", "净销售额")])
def test_t(monkeypatch, code, expected):
    monkeypatch.setattr(i18n, "lang", lambda: code)
    assert i18n.t("Net sales") == expected
    assert i18n.t("Not in the catalog") == "Not in the catalog"


@pytest.mark.parametrize("code, d0, d2", [("en", "$1,235", "$1,234.56"),
                                          ("fr", "1\u202f235\xa0$US", "1\u202f234,56\xa0$US"),
                                          ("zh", "US$1,235", "US$1,234.56")])
def test_money_by_language(monkeypatch, code, d0, d2):
    monkeypatch.setattr(i18n, "lang", lambda: code)
    assert (i18n.money(1234.56), i18n.money(1234.56, 2)) == (d0, d2)
    assert i18n.money(None) == "–"


@pytest.mark.parametrize("code", ["fr", "zh"])
@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_in_each_language(data_dir, page, code):
    at = AppTest.from_function(_page_script, args=(page, str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
    at.session_state["lang"] = code
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    title = {"overview": "Overview", "items": "Item performance", "expenses": "Expenses", "refunds": "Refunds",
             "forecast": "Forecast", "seasonality": "Seasonality", "reports": "Reports", "settings": "Settings"}[page]
    translated = i18n.CATALOG[title][1 if code == "zh" else 0]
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
