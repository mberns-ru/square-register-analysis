"""The Forecast page works with every model, and its picker changes the forecast."""

from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from services.ml.registry import FORECASTERS
from tests.test_app_smoke import ROOT, TIMEOUT, _page_script


def _render(data_dir, model):
    at = AppTest.from_function(_page_script, args=("forecast", str(data_dir), str(ROOT)), default_timeout=TIMEOUT)
    at.session_state["fc_model"] = model
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


@pytest.mark.parametrize("model", list(FORECASTERS))
def test_forecast_page_with_each_model(data_dir, model):
    at = _render(data_dir, model)
    text = " ".join(m.value for m in at.markdown)
    from services.ml.registry import model_label
    assert model_label(model) in text and "The forecasting models" in text
    table = at.dataframe[-1].value  # the models, most accurate first: just the name and how it works
    assert list(table.columns) == ["Model", "How it works"] and sorted(table["Model"]) == sorted(
        model_label(n) for n in FORECASTERS)


def test_picking_a_model_changes_the_forecast(data_dir):
    def total(at):
        return next(m.value for m in at.markdown if "Forecast net sales, next 30 days" in m.value)
    assert total(_render(data_dir, "seasonal_blend")) != total(_render(data_dir, "ensemble"))
