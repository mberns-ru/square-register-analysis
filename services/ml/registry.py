"""Name -> algorithm. Pages, the analyst and (later) API endpoints pick algorithms by these names."""

from __future__ import annotations

from services.ml.anomaly_zscore import WeekdayZScore
from services.ml.base import AnomalyDetector, Forecaster
from services.ml.seasonal_blend import SeasonalBlend

FORECASTERS: dict[str, type[Forecaster]] = {SeasonalBlend.name: SeasonalBlend}
DETECTORS: dict[str, type[AnomalyDetector]] = {WeekdayZScore.name: WeekdayZScore}

DEFAULT_FORECASTER = SeasonalBlend.name
DEFAULT_DETECTOR = WeekdayZScore.name


def get_forecaster(name: str = DEFAULT_FORECASTER, **params) -> Forecaster:
    if name not in FORECASTERS:
        raise ValueError(f"Unknown forecaster {name!r}. Available: {sorted(FORECASTERS)}")
    return FORECASTERS[name](**params)


def get_detector(name: str = DEFAULT_DETECTOR, **params) -> AnomalyDetector:
    if name not in DETECTORS:
        raise ValueError(f"Unknown anomaly detector {name!r}. Available: {sorted(DETECTORS)}")
    return DETECTORS[name](**params)


def available() -> dict[str, dict[str, str]]:
    """Every registered algorithm with its description (for a settings screen or an API listing)."""
    return {"forecasters": {n: c.description for n, c in FORECASTERS.items()},
            "detectors": {n: c.description for n, c in DETECTORS.items()}}
