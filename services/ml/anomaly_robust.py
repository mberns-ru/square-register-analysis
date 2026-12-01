"""Robust anomaly detection: each day against the median and MAD of the same weekday over a longer window."""

from __future__ import annotations

import numpy as np
import pandas as pd

from services.ml.base import AnomalyDetector

MAD_TO_SD = 1.4826  # makes the MAD comparable to a standard deviation for normally distributed data


def _trailing_median_mad(x: np.ndarray, k: int, min_periods: int) -> tuple[np.ndarray, np.ndarray]:
    """For each position, the median and the median absolute deviation (from that same median) of the up-to-k
    values before it. NaN where fewer than min_periods earlier values exist."""
    med, mad = np.full(len(x), np.nan), np.full(len(x), np.nan)
    for i in range(len(x)):
        window = x[max(0, i - k):i]
        window = window[~np.isnan(window)]
        if len(window) >= min_periods:
            m = np.median(window)
            med[i], mad[i] = m, np.median(np.abs(window - m))
    return med, mad


class RobustZScore(AnomalyDetector):
    name = "robust_zscore"
    description = ("Flags days whose net sales are more than `threshold` robust standard deviations (from the median "
                   "absolute deviation) away from the median of at least the previous 12 same weekdays. A few odd "
                   "days don't distort the baseline. Days with a baseline under $50 are ignored.")

    DEFAULT_THRESHOLD = 3.5  # the usual cut-off for MAD-based z-scores (Iglewicz & Hoaglin)

    def __init__(self, min_weeks: int = 12, min_baseline: float = 50.0, min_spread_share: float = 0.05):
        self.min_weeks, self.min_baseline, self.min_spread_share = min_weeks, min_baseline, min_spread_share

    def detect(self, daily: pd.Series, start, end, window: int = 28, threshold: float = 3.5) -> pd.DataFrame:
        d = daily.astype(float)
        k = max(self.min_weeks, window // 7)
        base = pd.Series(np.nan, index=d.index)
        spread = pd.Series(np.nan, index=d.index)
        for w in range(7):
            s = d[d.index.day_of_week == w]
            med, mad = _trailing_median_mad(s.to_numpy(), k, min_periods=max(4, k // 2))
            base[s.index], spread[s.index] = med, mad * MAD_TO_SD
        # A floor on the spread: a perfectly steady weekday mustn't turn every small change into an anomaly.
        spread = spread.clip(lower=base * self.min_spread_share)
        z = (d - base) / spread.replace(0, np.nan)
        out = pd.DataFrame({"Net Sales": d, "Baseline": base, "z": z})
        out = out[(out.index >= pd.Timestamp(start)) & (out.index <= pd.Timestamp(end))]
        out = out[(out["z"].abs() >= threshold) & (out["Baseline"] > self.min_baseline)]
        out["Change %"] = ((out["Net Sales"] - out["Baseline"]) / out["Baseline"] * 100).round(0)
        out["Weekday"] = out.index.day_name()
        return out.reset_index(names="Day").sort_values("Day", ascending=False)
