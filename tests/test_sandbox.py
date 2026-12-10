"""The analyst's code runner (services/sandbox.py): ordinary analyses work, escapes are refused, results stay
summaries."""

from __future__ import annotations

import pandas as pd
import pytest

from services import sandbox


@pytest.fixture(scope="module")
def frames(dataset):
    return dataset["tx"], dataset["items"]


def run(code, frames, **kw):
    return sandbox.run(code, *frames, **kw)


def test_an_analysis_returns_a_summary_table_and_printed_text(frames):
    out = run("pay = tx[tx['Event Type'] == 'Payment']\n"
              "result = pay.groupby('Daypart')['Net Sales'].agg(['count', 'mean']).round(2)\n"
              "print('days:', pay['Day'].nunique())", frames)
    t = out["result"]
    assert isinstance(t, pd.DataFrame) and list(t.columns) == ["Daypart", "count", "mean"]
    assert out["printed"].startswith("days:")


def test_scipy_and_sklearn_are_available(frames):
    out = run("from scipy import stats\nfrom sklearn.linear_model import LinearRegression\n"
              "d = tx.groupby('Day')[['Net Sales', 'Discounts']].sum()\n"
              "r, p = stats.pearsonr(d['Net Sales'], d['Discounts'])\n"
              "m = LinearRegression().fit(d[['Discounts']], d['Net Sales'])\n"
              "result = {'r': r, 'slope': float(m.coef_.tolist()[0])}", frames)
    assert set(out["result"]) == {"r", "slope"} and -1 <= out["result"]["r"] <= 1


@pytest.mark.parametrize("code, why", [
    ("import os\nresult = os.getcwd()", "import os isn't allowed"),
    ("import subprocess\nresult = 1", "import subprocess isn't allowed"),
    ("result = open('/etc/hosts').read()", "name 'open' is not defined"),
    ("result = ().__class__.__bases__", "attribute .__"),
    ("result = getattr(tx, 'to_csv')", "name 'getattr' is not defined"),
    ("result = pd.read_csv('/etc/hosts')", "attribute .read_csv"),
    ("tx.to_csv('x.csv')\nresult = 1", "attribute .to_csv"),
    ("result = np.load('x.npy')", "attribute .load"),
    ("result = pd.io", "attribute .io"),
    ("result = tx.query('Tip > 1')", "attribute .query"),
    ("result = '{0.__class__}'.format(1)", "attribute .format"),
    ("g = (i for i in [1])\nresult = g.gi_frame", "attribute .gi_frame"),
    ("class A:\n    pass\nresult = 1", "ClassDef isn't allowed"),
    ("from pandas import *\nresult = 1", "importing * isn't allowed"),
    ("x = 1", "must assign its answer to a variable named `result`"),
])
def test_escapes_are_refused(frames, code, why):
    with pytest.raises(sandbox.SandboxError, match=None) as e:
        run(code, frames)
    assert why in str(e.value)


def test_imported_modules_hand_out_only_allowed_parts(frames):
    with pytest.raises(sandbox.SandboxError, match="isn't allowed"):
        run("import numpy\nresult = numpy.ctypeslib", frames)
    with pytest.raises(sandbox.SandboxError, match="isn't allowed"):
        run("import pandas\nm = pandas.api\nresult = 1", frames)


def test_the_data_s_own_rows_and_identifiers_are_refused(frames):
    with pytest.raises(sandbox.SandboxError, match="rows of the data itself"):
        run("result = items.head(30)[['Day', 'Item', 'Qty', 'Net Sales']]", frames)
    with pytest.raises(sandbox.SandboxError, match="includes Customer ID"):
        run("result = tx.groupby('Customer ID')['Net Sales'].sum().nlargest(5)", frames)
    # changing the frames inside the code doesn't change what the check compares against
    with pytest.raises(sandbox.SandboxError, match="rows of the data itself"):
        run("items['Qty'] = 0\nresult = items.head(30)[['Day', 'Item', 'Price Point Name', 'Category']]", frames)


def test_runaway_code_is_stopped(frames):
    with pytest.raises(sandbox.SandboxError, match="ran longer than"):
        run("while True:\n    pass", frames, timeout=5)


def test_no_files_are_written_and_no_secrets_are_inherited(frames, monkeypatch, tmp_path):
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "sk-should-not-leak")
    assert "SUPABASE_SERVICE_ROLE_KEY" not in sandbox._env()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(sandbox.SandboxError):
        run("tx.head(3).agg('to_csv', 'out.csv')\nresult = 1", frames)
    assert not list(tmp_path.iterdir())


def test_the_analyst_shows_the_code_it_ran(metrics):
    from services.analyst import service
    from services.analyst.llm.base import ToolCall
    from tests.conftest import DATA_MAX, LAST_90
    from utils.dates import Period

    code = "result = tx.groupby('Daypart')['Tip'].mean().round(2)"

    class Scripted:
        label, model, turn = "Fake", "fake", 0

        def chat(self, system, msgs, tools, max_tokens):
            self.turn += 1
            if self.turn == 1:
                return type("R", (), {"wants_tools": True, "parts": [], "tool_calls": [
                    ToolCall("t1", "run_python", {"code": code, "purpose": "Average tip by daypart"})]})()
            self.last = msgs[-1]["results"][0].content
            return type("R", (), {"wants_tools": False, "text": "Done."})()

    p = Scripted()
    a = service.answer_with_llm(p, "Tips by time of day?", metrics, Period(*LAST_90, "x"),
                                pd.Timestamp("2024-09-01").date(), DATA_MAX, [])
    assert a.calls == [f"run_python(purpose=Average tip by daypart)\n{code}"]
    assert [t for t, _ in a.tables] == ["Average tip by daypart"] and "Daypart" in p.last
