"""What the analyst returns, whichever planner produced it."""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd


@dataclass
class Answer:
    text: str
    calls: list[str] = field(default_factory=list)
    tables: list[tuple[str, pd.DataFrame]] = field(default_factory=list)
    bars: list[tuple[str, float]] | None = None
    range_note: str = ""
    engine: str = "rule-based"
