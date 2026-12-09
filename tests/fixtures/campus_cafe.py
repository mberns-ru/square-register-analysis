"""A synthetic campus café's daily net sales, with the seasonality a Rutgers café actually has, for evaluating
forecasters. Deterministic (fixed seed). Not used by the app.

What drives sales here, and what a model can know about it:
- the academic calendar: busy in session, quiet in summer and on breaks, a rush at move-in, extra study traffic at
  finals. The TRUE dates are the rule-based ones in utils/academic_calendar.py shifted 0-3 days at random, so a
  model that uses the rules is close but never exact;
- public holidays: closed on Thanksgiving, Christmas and New Year's Day, slower on the others;
- football home games: some fall Saturdays are much busier. Only `known_events()` lists them, and only for the
  past seasons (as a business might record them), never the future ones;
- weather: day-to-day swings (a correlated random series plus occasional storms) that no model can see;
- growth of ~8% a year, and weekday shape (Friday/Saturday busiest).
"""

from __future__ import annotations

import random
from datetime import date, timedelta

import numpy as np
import pandas as pd

from utils.academic_calendar import academic_terms, public_holidays

SEED = 2026
START, END = date(2023, 9, 1), date(2026, 8, 31)
WEEKDAY = [0.92, 0.97, 1.0, 1.0, 1.1, 1.18, 0.85]
EFFECT = {"fall": 1.0, "spring": 1.0, "summer": 0.45, "winter_break": 0.35, "winter_break_jan": 0.4,
          "thanksgiving_recess": 0.3, "spring_break": 0.42, "fall_finals": 1.25, "spring_finals": 1.25,
          "move_in": 1.55}
CLOSED = {"Thanksgiving Day", "Christmas Day", "New Year's Day"}


def _true_terms(rng: random.Random) -> list[tuple[date, date, str]]:
    out = []
    for y in range(START.year - 1, END.year + 2):
        for name, (a, b) in academic_terms(y).items():
            shift = rng.randint(-3, 3)
            out.append((a + timedelta(days=shift), b + timedelta(days=shift), name))
    return out


def _football(rng: random.Random) -> list[date]:
    games = []
    for y in range(START.year, END.year + 1):
        sats = [d for d in pd.date_range(date(y, 9, 1), date(y, 11, 30)) if d.weekday() == 5]
        games += [d.date() for d in rng.sample(sats, 6)]
    return sorted(games)


def daily_sales(seed: int = SEED) -> pd.Series:
    rng = random.Random(seed)
    nrng = np.random.default_rng(seed)
    days = pd.date_range(START, END)
    mult = pd.Series(1.0, index=days)
    for a, b, name in sorted(_true_terms(rng), key=lambda t: t[2] in ("fall", "spring")):  # breaks override terms
        m = (days >= pd.Timestamp(a)) & (days <= pd.Timestamp(b))
        mult[m] = EFFECT[name] if name in EFFECT else mult[m]
    for d, name in public_holidays(START, END).items():
        mult[pd.Timestamp(d)] = 0.0 if name in CLOSED else mult[pd.Timestamp(d)] * 0.75
    for g in _football(rng):
        if START <= g <= END:
            mult[pd.Timestamp(g)] *= 1.6
    weather = np.zeros(len(days))  # AR(1) weather effect, plus storms
    for i in range(1, len(days)):
        weather[i] = 0.7 * weather[i - 1] + nrng.normal(0, 0.05)
    storms = nrng.random(len(days)) < 0.02
    growth = 1 + 0.08 * (days - pd.Timestamp(START)).days / 365
    base = 900 * np.array([WEEKDAY[d.weekday()] for d in days]) * growth
    noise = nrng.normal(1, 0.06, len(days))
    sales = base * mult.to_numpy() * (1 + weather) * np.where(storms, 0.7, 1.0) * noise
    return pd.Series(np.round(np.clip(sales, 0, None), 2), index=days, name="Net Sales")


def known_events(seed: int = SEED, through: date | None = None) -> pd.DataFrame:
    """The football home games a business would have written down: past ones only (through `through`)."""
    rng = random.Random(seed)  # same random draws as daily_sales: replay the term shifts first
    _true_terms(rng)
    games = _football(rng)
    if through is not None:
        games = [g for g in games if g <= through]
    return pd.DataFrame({"date": games, "end": games, "kind": "event", "label": "Football home game"})
