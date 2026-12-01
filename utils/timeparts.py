"""Time-of-day helpers."""

from __future__ import annotations

import pandas as pd

from utils.constants import DAYPART_BINS, DAYPARTS


def daypart(hour: pd.Series) -> pd.Series:
    """Map hours (0-23) to Morning / Midday / Afternoon / Evening; missing hours stay missing."""
    return pd.cut(hour, bins=DAYPART_BINS, labels=DAYPARTS).astype("object")


def parse_hour(time_text: pd.Series) -> pd.Series:
    """'08:14:33' -> 8; unparseable -> NaN."""
    return pd.to_datetime(time_text, format="%H:%M:%S", errors="coerce").dt.hour
