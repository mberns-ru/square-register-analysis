"""The default anomaly detector: each day against the trailing median and spread of the same weekday."""

from __future__ import annotations

import numpy as np
import pandas as pd

from services.ml.base import AnomalyDetector


class WeekdayZScore(AnomalyDetector):
    name = "weekday_zscore"
    description = ("Flags days whose net sales sit more than `threshold` standard deviations from the median of the "
                   "same weekday over the trailing `window` days. Days with a baseline under $50 are ignored.")

    def __init__(self, min_baseline: float = 50.0):
        self.min_baseline = min_baseline

    def detect(self, daily: pd.Series, start, end, window: int = 28, threshold: float = 2.0) -> pd.DataFrame:
        d = daily
        dow = d.index.day_of_week
        # baseline: same weekday over trailing `window` days
        base = pd.Series(index=d.index, dtype=float)
        sd = pd.Series(index=d.index, dtype=float)
        for w in range(7):
            s = d[dow == w]
            k = max(2, window // 7)
            base[s.index] = s.shift(1).rolling(k, min_periods=2).median()
            sd[s.index] = s.shift(1).rolling(k, min_periods=2).std()
        z = (d - base) / sd.replace(0, np.nan)
        out = pd.DataFrame({"Net Sales": d, "Baseline": base, "z": z})
        out = out[(out.index >= pd.Timestamp(start)) & (out.index <= pd.Timestamp(end))]
        out = out[(out["z"].abs() >= threshold) & (out["Baseline"] > self.min_baseline)]
        out["Change %"] = ((out["Net Sales"] - out["Baseline"]) / out["Baseline"] * 100).round(0)
        out["Weekday"] = out.index.day_name()
        return out.reset_index(names="Day").sort_values("Day", ascending=False)
