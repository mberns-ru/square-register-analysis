"""Saving uploaded exports in the background, so the app stays usable while a big set of files is saved.

A job saves its files one at a time in a worker thread (transactions first: line items must reference saved
transactions) and records its progress on itself. The thread never calls Streamlit; the sidebar reads the job's
progress on a timer (frontend/app.py) and reloads the business's data once the job is done.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from services.dataset import UploadResult


@dataclass
class UploadJob:
    business_id: str
    files: list[tuple[str, str, bytes]]   # (kind, file name, contents), in saving order
    signature: tuple                      # which set of uploads this job saves (to avoid saving it twice)
    done: int = 0
    current: str | None = None
    results: list[UploadResult] = field(default_factory=list)
    finished: bool = False
    _thread: threading.Thread | None = field(default=None, repr=False)

    @property
    def total(self) -> int:
        return len(self.files)

    def start(self, backend) -> UploadJob:
        self._thread = threading.Thread(target=self._run, args=(backend,), name="upload-job", daemon=True)
        self._thread.start()
        return self

    def _run(self, backend) -> None:
        try:
            for kind, name, data in self.files:
                self.current = name
                try:
                    tx, items = ([(name, data)], []) if kind == "transactions" else ([], [(name, data)])
                    self.results += backend.save_uploads(self.business_id, tx, items)
                except Exception as e:  # noqa: BLE001  (a failed file doesn't stop the others)
                    self.results.append(UploadResult(name, kind, error=str(e)))
                self.done += 1
        finally:
            self.current, self.finished = None, True

    def wait(self, timeout: float | None = None) -> None:
        """Block until the job is done (for tests and scripts)."""
        if self._thread is not None:
            self._thread.join(timeout)


def new_job(business_id: str, tx_sources: list, item_sources: list, signature: tuple) -> UploadJob:
    files = [("transactions", n, s) for n, s in tx_sources] + [("items", n, s) for n, s in item_sources]
    return UploadJob(business_id, files, signature)


@dataclass
class LoadJob:
    """Loading a business's saved data in a worker thread, so signing in lands on the dashboard straight away and
    the pages fill in when the data arrives. A timeout is retried once (a busy moment on the database)."""
    business_id: str
    result: dict | None = None
    error: str | None = None
    finished: bool = False
    stamp: str | None = None  # the newest upload when loading began (models/repositories/uploads.latest_stamp)
    _thread: threading.Thread | None = field(default=None, repr=False)

    def start(self, backend) -> LoadJob:
        self._thread = threading.Thread(target=self._run, args=(backend,), name="load-job", daemon=True)
        self._thread.start()
        return self

    def _run(self, backend) -> None:
        import httpx
        try:
            try:  # read before the data, so an upload landing mid-load is still picked up next time
                self.stamp = backend.latest_upload(self.business_id)
            except Exception:  # noqa: BLE001 - only used to spot newer uploads; loading goes on without it
                self.stamp = None
            for attempt in (1, 2):
                try:
                    self.result = backend.load_dataset(self.business_id)
                    return
                except (httpx.TimeoutException, httpx.NetworkError) as e:
                    if attempt == 2:
                        self.error = ("Your data is taking too long to load. The database may be busy or waking up; "
                                      f"refresh the page in a moment. ({type(e).__name__})")
        except Exception as e:  # noqa: BLE001
            self.error = f"Couldn't load your data: {e}"
        finally:
            self.finished = True

    def wait(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)
