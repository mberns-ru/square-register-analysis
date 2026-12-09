"""What's happening on a given day for a campus café: the Rutgers–New Brunswick academic calendar, US public
holidays, and the business's own events and closures.

The academic calendar is APPROXIMATE: rules that match Rutgers' usual pattern (fall classes start the Tuesday after
Labor Day, Thanksgiving recess Wednesday–Sunday, spring classes start around the third Tuesday of January, spring
break the nine days from the first Saturday on or after March 10, finals in mid-December and early May, commencement mid-May).
Exact dates differ some years; list the real ones, and local events (football home games, move-in, graduation,
closures), in an events file to override or add to them:

    date,end,kind,label            # end and label optional; kind: event | closed | break | session
    2026-09-12,,event,Football home game
    2026-12-24,2026-12-26,closed,Holiday closure
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd

KINDS = ("event", "closed", "break", "session")


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The n-th given weekday (Mon=0) of a month; n=-1 for the last one."""
    if n > 0:
        d = date(year, month, 1)
        d += timedelta(days=(weekday - d.weekday()) % 7)
        return d + timedelta(weeks=n - 1)
    d = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def academic_terms(year: int) -> dict[str, tuple[date, date]]:
    """Approximate Rutgers–New Brunswick periods for one calendar year (start, end inclusive)."""
    labor_day = _nth_weekday(year, 9, 0, 1)
    fall_start = labor_day + timedelta(days=1)
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    spring_start = _nth_weekday(year, 1, 1, 3)
    sb = date(year, 3, 10)
    spring_break_start = sb + timedelta(days=(5 - sb.weekday()) % 7)  # first Saturday on or after March 10
    return {
        "spring": (spring_start, date(year, 5, 1)),
        "spring_break": (spring_break_start, spring_break_start + timedelta(days=8)),
        "spring_finals": (date(year, 5, 4), date(year, 5, 12)),
        "summer": (date(year, 5, 13), fall_start - timedelta(days=1)),
        "move_in": (fall_start - timedelta(days=5), fall_start - timedelta(days=1)),
        "fall": (fall_start, date(year, 12, 11)),
        "thanksgiving_recess": (thanksgiving - timedelta(days=1), thanksgiving + timedelta(days=3)),
        "fall_finals": (date(year, 12, 14), date(year, 12, 22)),
        "winter_break": (date(year, 12, 23), date(year, 12, 31)),
        "winter_break_jan": (date(year, 1, 1), spring_start - timedelta(days=1)),
    }


def public_holidays(start: date, end: date) -> dict[date, str]:
    from pandas.tseries.holiday import USFederalHolidayCalendar
    cal = USFederalHolidayCalendar()
    hol = cal.holidays(start=start, end=end, return_name=True)
    out = {d.date(): name for d, name in hol.items()}
    for y in range(start.year, end.year + 1):  # widely observed, not federal
        for d, name in ((date(y, 12, 24), "Christmas Eve"), (date(y, 12, 31), "New Year's Eve")):
            if start <= d <= end:
                out.setdefault(d, name)
    return out


def load_events(path: str | Path | None) -> pd.DataFrame:
    """The business's own calendar (see the module docstring); empty if there is no file."""
    cols = ["date", "end", "kind", "label"]
    if not path or not Path(path).is_file():
        return pd.DataFrame(columns=cols)
    ev = pd.read_csv(path, dtype=str, keep_default_na=False)
    ev["date"] = pd.to_datetime(ev["date"]).dt.date
    ev["end"] = [pd.Timestamp(e).date() if e else d for d, e in zip(ev["date"], ev.get("end", [""] * len(ev)))]
    ev["kind"] = ev.get("kind", "event").where(ev.get("kind", "event").isin(KINDS), "event")
    ev["label"] = ev.get("label", "")
    return ev[cols]


def features(days: pd.DatetimeIndex, events: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per day: what the calendar says about it, as model features."""
    idx = pd.DatetimeIndex(days)
    out = pd.DataFrame(index=idx)
    for col in ("in_session", "finals", "break", "move_in", "summer", "holiday", "event", "closed"):
        out[col] = 0
    out["days_to_term_start"] = 60  # capped distance to the next semester start (a ramp-up signal)
    if len(idx) == 0:
        return out
    years = range(idx.min().year - 1, idx.max().year + 2)
    for y in years:
        t = academic_terms(y)
        for name, (a, b) in t.items():
            m = (idx >= pd.Timestamp(a)) & (idx <= pd.Timestamp(b))
            if name in ("spring", "fall"):
                out.loc[m, "in_session"] = 1
            elif name.endswith("finals"):
                out.loc[m, "finals"] = 1
            elif name == "summer":
                out.loc[m, "summer"] = 1
            elif name == "move_in":
                out.loc[m, "move_in"] = 1
            else:  # breaks and recesses
                out.loc[m, "break"] = 1
                out.loc[m, "in_session"] = 0
        for start in (t["fall"][0], t["spring"][0]):
            gap = (pd.Timestamp(start) - idx).days
            near = (gap >= 0) & (gap < out["days_to_term_start"].to_numpy())
            out.loc[near, "days_to_term_start"] = gap[near]
    for d in public_holidays(idx.min().date(), idx.max().date()):
        out.loc[out.index == pd.Timestamp(d), "holiday"] = 1
    if events is not None and len(events):
        for _, e in events.iterrows():
            m = (idx >= pd.Timestamp(e["date"])) & (idx <= pd.Timestamp(e["end"]))
            col = {"event": "event", "closed": "closed", "break": "break", "session": "in_session"}[e["kind"]]
            out.loc[m, col] = 1
            if e["kind"] == "break":
                out.loc[m, "in_session"] = 0
    return out


def describe(start: date, end: date, events: pd.DataFrame | None = None) -> list[str]:
    """Plain-language list of what the calendar expects between start and end (for people and for Claude)."""
    lines = []
    for y in range(start.year, end.year + 1):
        for name, (a, b) in academic_terms(y).items():
            if a <= end and b >= start:
                lines.append(f"{max(a, start)} to {min(b, end)}: {name.replace('_', ' ')} (approximate)")
    for d, name in sorted(public_holidays(start, end).items()):
        lines.append(f"{d}: {name}")
    if events is not None:
        for _, e in events.iterrows():
            if e["date"] <= end and e["end"] >= start:
                lines.append(f"{e['date']} to {e['end']}: {e['kind']} {e['label']}".rstrip())
    return sorted(lines)
