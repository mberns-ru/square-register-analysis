"""Tiny snapshot helper: compare a result with the JSON saved in tests/snapshots/.

Results are converted to plain JSON (DataFrames keep their columns, index and values; floats are rounded to
6 decimals) and compared with a small tolerance (2e-6 absolute: one unit of the 6-decimal rounding, so last-bit
float differences from a different summation order pass). To record new expected values after an intended change:

    UPDATE_SNAPSHOTS=1 pytest

and review the JSON diff in git before committing it.
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

SNAP_DIR = Path(__file__).resolve().parent / "snapshots"


def canon(x):
    """Convert a result into JSON-safe, order-stable plain data."""
    if isinstance(x, pd.DataFrame):
        return {"columns": [str(c) for c in x.columns], "index": [canon(i) for i in x.index],
                "data": [[canon(v) for v in row] for row in x.itertuples(index=False, name=None)]}
    if isinstance(x, pd.Series):
        return {"name": canon(x.name), "index": [canon(i) for i in x.index], "data": [canon(v) for v in x.tolist()]}
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return {f.name: canon(getattr(x, f.name)) for f in dataclasses.fields(x)}
    if isinstance(x, dict):
        return {str(canon(k)): canon(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [canon(v) for v in x]
    if isinstance(x, (pd.Timestamp, datetime, date)):
        return None if pd.isna(x) else x.isoformat()
    if isinstance(x, pd.Period):
        return str(x)
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if isinstance(x, (np.integer, int)):
        return int(x)
    if isinstance(x, (np.floating, float)):
        return None if math.isnan(x) else (round(float(x), 6) if math.isfinite(x) else str(x))
    if x is None or x is pd.NaT or (not isinstance(x, str) and pd.isna(x)):
        return None
    return x if isinstance(x, str) else str(x)


def _diff(a, b, path="$", rel_tol: float = 1e-7) -> str | None:
    """Return the path of the first difference, or None if equal (floats within tolerance)."""
    if isinstance(a, float) or isinstance(b, float):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
            return None if math.isclose(a, b, rel_tol=rel_tol, abs_tol=2e-6) else f"{path}: expected {b!r}, got {a!r}"
        return f"{path}: expected {b!r}, got {a!r}"
    if type(a) is not type(b):
        return f"{path}: expected {type(b).__name__} {b!r:.80}, got {type(a).__name__} {a!r:.80}"
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return f"{path}: keys differ, missing {sorted(b.keys() - a.keys())}, extra {sorted(a.keys() - b.keys())}"
        for k in b:
            if (d := _diff(a[k], b[k], f"{path}.{k}", rel_tol)) is not None:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: expected length {len(b)}, got {len(a)}"
        for i, (x, y) in enumerate(zip(a, b)):
            if (d := _diff(x, y, f"{path}[{i}]", rel_tol)) is not None:
                return d
        return None
    return None if a == b else f"{path}: expected {b!r:.120}, got {a!r:.120}"


def assert_snapshot(name: str, result, rel_tol: float = 1e-7) -> None:
    """rel_tol: allowed relative difference for numbers. Keep the default; loosen it only for results that
    legitimately vary across machines (iteratively fitted models on different math libraries)."""
    path = SNAP_DIR / f"{name}.json"
    got = json.loads(json.dumps(canon(result)))  # normalize (e.g. tuples -> lists) exactly as stored
    if os.environ.get("UPDATE_SNAPSHOTS"):
        SNAP_DIR.mkdir(exist_ok=True)
        path.write_text(json.dumps(got, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        return
    if not path.exists():
        raise AssertionError(f"No snapshot {path.name}. Record it with: UPDATE_SNAPSHOTS=1 pytest")
    expected = json.loads(path.read_text(encoding="utf-8"))
    if (d := _diff(got, expected, rel_tol=rel_tol)) is not None:
        raise AssertionError(f"{name} changed from its snapshot at {d}")
