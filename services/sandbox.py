"""Runs analyst-written pandas code against a business's data, away from the app.

The code runs in a separate, short-lived Python process (services/sandbox_child.py) that has no secrets in its
environment, no network, can't write files or start processes, sees only an empty working directory and gets a CPU
and wall-clock time limit; the code itself may use only a vetted subset of Python and of pandas / numpy / scipy /
scikit-learn. What comes back is JSON: tables, numbers and printed text, never objects.

The model that wrote the code never sees the data it ran on: only the result, trimmed (services/analyst/service.py),
and results that are the data's own rows or include identifiers are refused in the child.
"""

from __future__ import annotations

import json
import os
import pickle
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

CHILD = Path(__file__).with_name("sandbox_child.py")
TIMEOUT_SECONDS = 30   # wall clock, including starting Python and loading pandas
CPU_SECONDS = 20


class SandboxError(ValueError):
    """The code was refused, failed or ran too long (the message is meant for the model to fix its code)."""


def _env() -> dict:
    """A bare environment: nothing of the app's (keys, tokens) reaches the child. Single-threaded math libraries."""
    keep = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "TMPDIR") if k in os.environ}
    return {**keep, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
            "PYTHONHASHSEED": "0"}


def _decode(x):
    if isinstance(x, dict) and "__table__" in x:
        t = x["__table__"]
        return pd.DataFrame(t["data"], columns=t["columns"])
    if isinstance(x, dict):
        return {k: _decode(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_decode(v) for v in x]
    return x


def run(code: str, tx: pd.DataFrame, items: pd.DataFrame, timeout: float = TIMEOUT_SECONDS) -> dict:
    """Run `code` (which must assign `result`) with `tx` and `items` defined; returns {"result", "printed"}."""
    job = pickle.dumps({"code": code, "tx": tx, "items": items, "cpu_seconds": CPU_SECONDS},
                       protocol=pickle.HIGHEST_PROTOCOL)
    with tempfile.TemporaryDirectory(prefix="analyst-") as cwd:
        try:
            proc = subprocess.run([sys.executable, "-I", "-B", str(CHILD)], input=job, capture_output=True,
                                  timeout=timeout, cwd=cwd, env=_env(), check=False)
        except subprocess.TimeoutExpired:
            raise SandboxError(f"the code ran longer than {int(timeout)} s and was stopped; make it simpler or "
                               "work on less data") from None
    try:
        reply = json.loads(proc.stdout.decode("utf-8", "replace") or "null")
    except json.JSONDecodeError:
        reply = None
    if not isinstance(reply, dict):
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        hint = " (stopped at the CPU time limit)" if proc.returncode in (-9, -24, 152, 137) else ""
        raise SandboxError(f"the code crashed{hint}: {err[-1][:300] if err else f'exit {proc.returncode}'}")
    if not reply.get("ok"):
        raise SandboxError(reply.get("error", "failed"))
    return {"result": _decode(reply.get("result")), "printed": reply.get("printed", "")}
