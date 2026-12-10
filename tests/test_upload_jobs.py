"""Uploads save in a background thread: progress is visible while it runs, failures don't stop the other files,
and the app keeps serving the data it already has until the save is done."""

from __future__ import annotations

import threading

import pytest

from frontend.upload_jobs import new_job
from services.dataset import UploadResult


class SlowBackend:
    """Saves one file per call; each save waits for the test to let it through."""

    def __init__(self, fail: str | None = None):
        self.calls, self.gate, self.fail = [], threading.Semaphore(0), fail

    def save_uploads(self, bid, tx, items):
        self.gate.acquire(timeout=5)
        (name, _), kind = (tx[0], "transactions") if tx else (items[0], "items")
        self.calls.append((kind, name))
        if name == self.fail:
            raise TimeoutError("read timed out")
        return [UploadResult(name, kind, saved=10)]


def test_files_save_in_order_with_progress():
    be = SlowBackend()
    job = new_job("b1", [("jan.csv", b"t"), ("feb.csv", b"t")], [("jan-items.csv", b"i")], ("sig",)).start(be)
    assert not job.finished and job.done == 0 and job.total == 3  # nothing saved yet: the caller isn't blocked
    be.gate.release()
    be.gate.release()
    be.gate.release()
    job.wait(5)
    assert job.finished and job.done == 3 and job.current is None
    assert be.calls == [("transactions", "jan.csv"), ("transactions", "feb.csv"), ("items", "jan-items.csv")]


def test_a_failed_file_is_reported_and_the_rest_still_save():
    be = SlowBackend(fail="feb.csv")
    for _ in range(3):
        be.gate.release()
    job = new_job("b1", [("jan.csv", b"t"), ("feb.csv", b"t")], [("jan-items.csv", b"i")], ("sig",)).start(be)
    job.wait(5)
    assert [(r.file_name, r.error) for r in job.results] == [
        ("jan.csv", None), ("feb.csv", "read timed out"), ("jan-items.csv", None)]


def _sidebar_script(root: str):
    import sys
    sys.path.insert(0, root)
    import streamlit as st

    from frontend.views import login
    login.upload_progress()
    login.upload_summary(st.session_state.get("upload_results"))


def test_sidebar_shows_progress_then_reloads_when_done():
    from pathlib import Path

    from streamlit.testing.v1 import AppTest
    job = new_job("b1", [("jan.csv", b"t"), ("feb.csv", b"t")], [], ("sig",))
    job.done, job.current = 1, "feb.csv"  # half way through (not started: the test drives its state)
    at = AppTest.from_function(_sidebar_script, args=(str(Path(__file__).resolve().parents[1]),))
    at.session_state["_upload_job"] = job
    at.session_state["_db_ds"] = ("b1", {"old": True})  # the data loaded before the upload
    at.run()
    assert not at.exception
    assert at.get("progress")[0].proto.text == "Saving 2 of 2: feb.csv"
    assert at.session_state["_db_ds"] == ("b1", {"old": True})  # the app keeps using the data it has

    job.results = [UploadResult("jan.csv", "transactions", saved=10), UploadResult("feb.csv", "transactions", saved=12)]
    job.done, job.current, job.finished = 2, None, True
    at.run()
    assert not at.exception
    assert "_upload_job" not in at.session_state and "_db_ds" not in at.session_state  # reloads with the new rows
    assert [r.saved for r in at.session_state["upload_results"]] == [10, 12]


class VersionedBackend:
    """Data that changes when someone uploads; each load waits for the test to let it through."""

    def __init__(self):
        self.version, self.gate = 1, threading.Semaphore(0)

    def latest_upload(self, bid):
        return f"upload-{self.version}"

    def load_dataset(self, bid):
        self.gate.acquire(timeout=5)
        return {"version": self.version}


def _app_script(root: str):
    import sys
    sys.path.insert(0, root)
    import streamlit as st

    from frontend import session
    st.session_state["_seen"] = session.business_dataset([], [])
    session.watch_for_new_data(check_every=0)


def test_new_uploads_load_in_the_background_while_the_current_data_stays(monkeypatch):
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    from frontend import session
    be = VersionedBackend()
    monkeypatch.setattr(session, "business_id", lambda: "b1")
    monkeypatch.setattr(session, "using_database", lambda: True)
    monkeypatch.setattr(session, "backend", lambda: be)
    at = AppTest.from_function(_app_script, args=(str(Path(__file__).resolve().parents[1]),))

    at.run()  # first visit: loading in the background, nothing to show yet
    assert at.session_state["_seen"] is None
    be.gate.release()
    at.session_state["_load_job"].wait(5)
    at.run()
    assert at.session_state["_seen"] == {"version": 1} and at.session_state["_db_stamp"] == ("b1", "upload-1")

    be.version = 2  # a teammate uploads
    at.run()  # the watcher notices and reloads in the background...
    assert "_refresh_job" in at.session_state
    assert at.session_state["_seen"] == {"version": 1}  # ...while the pages keep the data they have
    assert any("Updating with the latest uploads" in c.value for c in at.caption)

    be.gate.release()
    at.session_state["_refresh_job"].wait(5)
    at.run()  # the new data swaps in
    assert at.session_state["_seen"] == {"version": 2} and at.session_state["_db_stamp"] == ("b1", "upload-2")
    assert "_refresh_job" not in at.session_state


def test_no_reload_starts_while_an_upload_is_still_saving(monkeypatch):
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    from frontend import session
    be = VersionedBackend()
    monkeypatch.setattr(session, "business_id", lambda: "b1")
    monkeypatch.setattr(session, "using_database", lambda: True)
    monkeypatch.setattr(session, "backend", lambda: be)
    at = AppTest.from_function(_app_script, args=(str(Path(__file__).resolve().parents[1]),))
    at.run()
    be.gate.release()
    at.session_state["_load_job"].wait(5)
    at.run()

    up = new_job("b1", [("jan.csv", b"t"), ("feb.csv", b"t")], [], ("sig",))
    up.done = 1  # jan.csv is saved (the newest upload changed), feb.csv is still going
    at.session_state["_upload_job"] = up
    be.version = 2
    at.run()
    assert "_refresh_job" not in at.session_state  # one reload when the whole upload is done, not one per file

    up.finished = True
    del at.session_state["_upload_job"]
    at.run()
    assert "_refresh_job" in at.session_state
    be.gate.release()
    at.session_state["_refresh_job"].wait(5)


def test_a_timed_out_save_is_tried_once_more(monkeypatch, data_dir):
    import httpx

    from services import dataset
    calls = []

    def ingest(*args, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadTimeout("The read operation timed out")
        return {"saved": 5, "rejected": 0, "replaced_uploads": 1}

    monkeypatch.setattr(dataset.uploads, "ingest", ingest)
    path = sorted((data_dir / "items").glob("*.csv"))[0]
    res = dataset.save_upload(object(), "b1", path.name, path, "items")
    assert res.error is None and res.saved == 5 and len(calls) == 2

    calls.clear()
    monkeypatch.setattr(dataset.uploads, "ingest", lambda *a, **k: (calls.append(1), ingest_fail())[1])

    def ingest_fail():
        raise httpx.ReadTimeout("The read operation timed out")
    res = dataset.save_upload(object(), "b1", path.name, path, "items")
    assert res.error == "The read operation timed out" and len(calls) == 2  # gives up after the second try


# Loaded data shared across sessions ---------------------------------------------------------------------------
def test_shared_data_loads_once_per_upload_and_each_caller_gets_a_copy():
    from frontend.upload_jobs import SharedDatasets
    shared, loads = SharedDatasets(), []

    def load():
        loads.append(1)
        return {"rows": [1, 2, 3]}

    a = shared.get("b1", "upload-1", load)
    b = shared.get("b1", "upload-1", load)  # a second person, or a refresh
    assert len(loads) == 1 and a == b == {"rows": [1, 2, 3]}
    a["rows"].append(4)  # one session changing its data doesn't touch anyone else's
    assert shared.get("b1", "upload-1", load) == {"rows": [1, 2, 3]}

    shared.get("b1", "upload-2", load)  # someone uploaded: fresh data
    shared.get("b2", "upload-1", load)  # another business has its own data
    assert len(loads) == 3
    shared.get("b1", None, load)  # no uploads yet (no stamp): never shared
    shared.get("b1", None, load)
    assert len(loads) == 5


def test_people_arriving_mid_load_wait_for_it_instead_of_loading_again():
    from frontend.upload_jobs import SharedDatasets
    shared, gate, loads = SharedDatasets(), threading.Event(), []

    def load():
        loads.append(1)
        gate.wait(5)
        return {"ok": True}

    results = []
    threads = [threading.Thread(target=lambda: results.append(shared.get("b1", "s", load))) for _ in range(3)]
    for th in threads:
        th.start()
    gate.set()
    for th in threads:
        th.join(5)
    assert len(loads) == 1 and results == [{"ok": True}] * 3


def test_a_failed_load_isnt_shared_and_the_next_caller_tries_again():
    from frontend.upload_jobs import SharedDatasets
    shared, calls = SharedDatasets(), []

    def load():
        calls.append(1)
        if len(calls) == 1:
            raise TimeoutError("database busy")
        return {"ok": True}

    with pytest.raises(TimeoutError):
        shared.get("b1", "s", load)
    assert shared.get("b1", "s", load) == {"ok": True} and len(calls) == 2


def test_shared_data_expires(monkeypatch):
    import time

    from frontend.upload_jobs import SharedDatasets
    shared, loads, now = SharedDatasets(ttl=60), [], [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    shared.get("b1", "s", lambda: loads.append(1) or {})
    now[0] += 61
    shared.get("b1", "s", lambda: loads.append(1) or {})
    assert len(loads) == 2
