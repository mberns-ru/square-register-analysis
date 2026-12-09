"""Compare every forecaster across a whole year of forecast windows.

    python scripts/evaluate_forecasts.py                 # the synthetic campus café (tests/fixtures/campus_cafe.py)
    python scripts/evaluate_forecasts.py --data data     # your own exports in data/transactions (git-ignored)
    python scripts/evaluate_forecasts.py --events events.csv --models seasonal_blend,calendar_aware

Nothing leaves this machine. Lower weekly MAPE is better; seasonal_naive is the no-model baseline.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from services.ml.base import rolling_evaluation  # noqa: E402
from services.ml.registry import FORECASTERS  # noqa: E402
from utils.academic_calendar import academic_terms, load_events  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", help="folder with transactions/*.csv (Square exports); default: synthetic café")
    ap.add_argument("--events", help="events CSV for the calendar-aware model")
    ap.add_argument("--models", default=",".join(FORECASTERS))
    ap.add_argument("--horizon", type=int, default=28)
    ap.add_argument("--step", type=int, default=14)
    args = ap.parse_args()

    if args.data:
        from services.ingestion import load_dataset
        tx = sorted((Path(args.data) / "transactions").glob("*.csv"))
        s = load_dataset([(p.name, p) for p in tx], [])["daily"]["Net Sales"]
        events = load_events(args.events)
        source = f"{len(tx)} export files in {args.data}"
    else:
        from tests.fixtures.campus_cafe import daily_sales, known_events
        s = daily_sales()
        events = load_events(args.events) if args.events else known_events(through=s.index.max().date())
        source = "synthetic campus café (football games known only for past seasons)"
    transitions = pd.DatetimeIndex([pd.Timestamp(a) for y in range(s.index.min().year, s.index.max().year + 1)
                                    for a, _ in academic_terms(y).values()])
    models = {}
    for name in args.models.split(","):
        cls = FORECASTERS[name]
        models[name] = cls(events=events) if name in ("calendar_aware", "ensemble") else cls()
    t = time.time()
    table = rolling_evaluation(models, s, horizon=args.horizon, step=args.step, transition_days=transitions)
    print(f"{source}: {s.index.min().date()} to {s.index.max().date()}, {args.horizon}-day forecasts every "
          f"{args.step} days over the last year ({time.time() - t:.0f}s)\n")
    print(table.round(1).to_string(index=False))


if __name__ == "__main__":
    main()
