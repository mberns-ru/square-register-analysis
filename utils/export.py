"""Turning tables into downloadable files."""

from __future__ import annotations

import pandas as pd


def to_csv_bytes(df: pd.DataFrame, index: bool = False) -> bytes:
    """UTF-8 CSV bytes, ready for a download button or an HTTP response. Lines end in \\n on every OS (pandas
    would otherwise use \\r\\n on Windows)."""
    return df.to_csv(index=index, lineterminator="\n").encode()
