"""Uploads save in a background thread: progress is visible while it runs, failures don't stop the other files,
and the app keeps serving the data it already has until the save is done."""

from __future__ import annotations

import threading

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
