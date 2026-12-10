"""Name -> algorithm. Pages, the analyst and (later) API endpoints pick algorithms by these names."""

from __future__ import annotations

from services.ml.anomaly_robust import RobustZScore
from services.ml.anomaly_zscore import WeekdayZScore
from services.ml.base import AnomalyDetector, Forecaster
from services.ml.calendar_aware import CalendarAware
from services.ml.ensemble import Ensemble
from services.ml.gradient_boosting import GradientBoosting
from services.ml.holt_winters import HoltWinters
from services.ml.sarima import Sarima
from services.ml.seasonal_blend import SeasonalBlend
from services.ml.seasonal_naive import SeasonalNaive

FORECASTERS: dict[str, type[Forecaster]] = {c.name: c for c in (SeasonalBlend, HoltWinters, GradientBoosting,
                                                                   Sarima, SeasonalNaive, CalendarAware, Ensemble)}
DETECTORS: dict[str, type[AnomalyDetector]] = {c.name: c for c in (WeekdayZScore, RobustZScore)}

DEFAULT_FORECASTER = SeasonalBlend.name

# How each model is named on screen
LABELS = {"seasonal_blend": "Seasonal blend", "holt_winters": "Holt-Winters", "gradient_boosting": "Gradient boosting",
          "sarima": "SARIMA", "seasonal_naive": "Seasonal naive", "calendar_aware": "Calendar aware",
          "ensemble": "Ensemble"}


def model_label(name: str) -> str:
    return LABELS.get(name, name.replace("_", " ").capitalize())
DEFAULT_DETECTOR = RobustZScore.name  # replaced weekday_zscore in Step 11 (it over-flagged)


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
