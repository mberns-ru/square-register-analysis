"""One logging setup for the whole app (Streamlit, and later the API)."""

from __future__ import annotations

import logging
import sys

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_ROOT = "databased"


class _StderrHandler(logging.StreamHandler):
    """Writes to whatever sys.stderr is at the time of each message (Streamlit and pytest swap it)."""

    @property
    def stream(self):
        return sys.stderr

    @stream.setter
    def stream(self, _value):
        pass


def configure(level: str | int = "INFO") -> logging.Logger:
    """Set up the app's root logger once (calling again only changes the level). Returns it."""
    root = logging.getLogger(_ROOT)
    if not any(getattr(h, "_databased", False) for h in root.handlers):
        h = _StderrHandler()
        h.setFormatter(logging.Formatter(FORMAT))
        h._databased = True  # type: ignore[attr-defined]
        root.addHandler(h)
        root.propagate = False
    root.setLevel(level.upper() if isinstance(level, str) else level)
    return root


def get_logger(name: str) -> logging.Logger:
    """A child of the app logger, e.g. get_logger(__name__) -> 'databased.services.ingestion'."""
    return logging.getLogger(f"{_ROOT}.{name}")
