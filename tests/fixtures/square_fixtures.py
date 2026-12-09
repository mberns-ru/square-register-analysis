"""Deterministic, made-up Square exports for tests.

Writes monthly ``transactions-YYYY-MM-01-YYYY-MM-01.csv`` and ``items-….csv`` files shaped like real Square
Dashboard exports (same column names, money as "$1,234.50" / "-$3.00"), covering two years so the forecast,
seasonality and year-over-year code paths all run. Every value comes from ``random.Random(SEED)``, so the
output is identical on every machine and Python version. No real business data is used.

Deliberate data-quality cases (each shows up in a LoadReport):
- voided payments                     -> LoadReport.voided
- an exact duplicate payment row      -> LoadReport.duplicates
- a row with an unparseable date      -> LoadReport.bad_dates
- the same month exported twice       -> "Duplicate files skipped"
- payments with no customer, cash sales with no deposit, an item with no category
- refunds that point back to their original payment through Payment ID
"""

from __future__ import annotations

import csv
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path

SEED = 694
START = date(2024, 9, 1)
END = date(2026, 8, 31)  # inclusive
CLOSED = {(12, 25), (1, 1), (11, 27)}  # month, day

LOCATION = "Elm Street Cafe"
STAFF = ["Robin Park", "Sam Ortiz", "Jules Moreau", "Kai Lennox"]
REFUND_REASONS = ["Wrong order", "Customer complaint", "Duplicate charge", ""]
TAX_RATE = 0.06625

# item, category, price
MENU = [
    ("Latte", "Coffee", 5.25), ("Americano", "Coffee", 3.75), ("Drip Coffee", "Coffee", 2.75),
    ("Cold Brew", "Coffee", 4.50), ("Chai Latte", "Tea", 5.00), ("Matcha Latte", "Tea", 5.75),
    ("Croissant", "Bakery", 3.95), ("Blueberry Muffin", "Bakery", 3.50), ("Bagel", "Bakery", 3.25),
    ("Avocado Toast", "Food", 9.50), ("Breakfast Sandwich", "Food", 7.95), ("Berry Smoothie", "Drinks", 6.50),
    ("Seasonal Special", "", 6.00),  # no category, as happens in real exports
]
MENU_WEIGHTS = [14, 9, 10, 7, 6, 4, 8, 6, 5, 4, 6, 3, 2]
WEEKDAY_FACTOR = [0.9, 0.95, 1.0, 1.0, 1.15, 1.3, 1.05]          # Mon..Sun
MONTH_FACTOR = {1: 0.85, 2: 0.95, 3: 1.0, 4: 1.05, 5: 1.0, 6: 0.8,  # college-town summer dip
                7: 0.7, 8: 0.75, 9: 1.1, 10: 1.1, 11: 1.0, 12: 0.85}
HOURS = list(range(7, 20))
HOUR_WEIGHTS = [6, 10, 9, 6, 7, 8, 5, 4, 4, 3, 2, 2, 1]

TX_COLUMNS = [
    "Date", "Time", "Time Zone", "Gross Sales", "Discounts", "Service Charges", "Net Sales", "Gift Card Sales",
    "Tax", "Tip", "Partial Refunds", "Total Collected", "Source", "Card", "Card Brand", "Cash", "Square Gift Card",
    "Other Tender", "Fees", "Net Total", "Transaction ID", "Payment ID", "Staff Name", "Event Type", "Location",
    "Dining Option", "Customer ID", "Deposit ID", "Refund Reason", "Transaction Status", "Cash App", "Channel",
]
ITEM_COLUMNS = [
    "Date", "Time", "Time Zone", "Category", "Item", "Qty", "Price Point Name", "SKU", "Gross Sales", "Discounts",
    "Net Sales", "Tax", "Transaction ID", "Payment ID", "Event Type", "Location", "Dining Option", "Channel",
]


def money(x: float) -> str:
    x = round(x + 0.0, 2)
    return f"-${abs(x):,.2f}" if x < 0 else f"${x:,.2f}"


def _month_starts(start: date, end: date):
    d = start.replace(day=1)
    while d <= end:
        nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
        yield d, nxt
        d = nxt


def generate(rng: random.Random) -> tuple[list[dict], list[dict]]:
    tx_rows: list[dict] = []
    item_rows: list[dict] = []
    n_tx = 0
    day = START
    while day <= END:
        if (day.month, day.day) in CLOSED:
            day += timedelta(days=1)
            continue
        years_in = (day - START).days / 365
        expected = 34 * WEEKDAY_FACTOR[day.weekday()] * MONTH_FACTOR[day.month] * (1 + 0.08 * years_in)
        count = max(0, round(rng.gauss(expected, expected * 0.18)))
        for _ in range(count):
            n_tx += 1
            hour = rng.choices(HOURS, HOUR_WEIGHTS)[0]
            t = time(hour, rng.randrange(60), rng.randrange(60))
            tx_id, pay_id = f"TX{n_tx:07d}", f"PAY{n_tx:07d}"
            dining = rng.choices(["For Here", "To Go", ""], [5, 4, 1])[0]
            lines = []
            for _ in range(rng.choices([1, 2, 3], [5, 3, 1])[0]):
                name, cat, price = rng.choices(MENU, MENU_WEIGHTS)[0]
                qty = rng.choices([1, 2], [9, 1])[0]
                gross = round(price * qty, 2)
                disc = -round(gross * 0.1, 2) if rng.random() < 0.06 else 0.0
                lines.append((name, cat, qty, gross, disc))
            gross = round(sum(g for *_, g, _ in lines), 2)
            disc = round(sum(d for *_, d in lines), 2)
            net = round(gross + disc, 2)
            tax = round(net * TAX_RATE, 2)
            tender = rng.choices(["card", "cash", "cashapp", "gift"], [80, 15, 3, 2])[0]
            tip = round(net * rng.choice([0.15, 0.18, 0.2]), 2) if tender == "card" and rng.random() < 0.5 else 0.0
            total = round(net + tax + tip, 2)
            fees = -round(total * 0.026 + 0.10, 2) if tender in ("card", "cashapp") else 0.0
            voided = rng.random() < 0.003
            row = {
                "Date": day.isoformat(), "Time": t.strftime("%H:%M:%S"), "Time Zone": "Eastern Time (US & Canada)",
                "Gross Sales": money(gross), "Discounts": money(disc), "Service Charges": money(0),
                "Net Sales": money(net), "Gift Card Sales": money(0), "Tax": money(tax), "Tip": money(tip),
                "Partial Refunds": money(0), "Total Collected": money(total), "Source": "Square Point of Sale",
                "Card": money(total if tender == "card" else 0), "Card Brand": "Visa" if tender == "card" else "",
                "Cash": money(total if tender == "cash" else 0),
                "Square Gift Card": money(total if tender == "gift" else 0), "Other Tender": money(0),
                "Fees": money(fees), "Net Total": money(total + fees), "Transaction ID": tx_id,
                "Payment ID": pay_id, "Staff Name": rng.choice(STAFF), "Event Type": "Payment",
                "Location": LOCATION, "Dining Option": dining,
                "Customer ID": f"CUST{rng.randrange(1, 400):04d}" if rng.random() < 0.2 else "",
                "Deposit ID": f"DEP{day:%Y%m%d}" if tender in ("card", "cashapp") else "",
                "Refund Reason": "", "Transaction Status": "Voided" if voided else "Complete",
                "Cash App": money(total if tender == "cashapp" else 0), "Channel": "Register",
            }
            tx_rows.append(row)
            for name, cat, qty, g, d in lines:
                item_rows.append({
                    "Date": day.isoformat(), "Time": row["Time"], "Time Zone": row["Time Zone"], "Category": cat,
                    "Item": name, "Qty": str(qty), "Price Point Name": "Regular", "SKU": "",
                    "Gross Sales": money(g), "Discounts": money(d), "Net Sales": money(g + d),
                    "Tax": money((g + d) * TAX_RATE), "Transaction ID": tx_id, "Payment ID": pay_id,
                    "Event Type": "Payment", "Location": LOCATION, "Dining Option": dining, "Channel": "Register",
                })
            # ~1% of completed payments are refunded in full 0-3 days later
            if not voided and rng.random() < 0.01:
                rday = min(day + timedelta(days=rng.randrange(4)), END)
                rtime = (datetime.combine(rday, t) + timedelta(minutes=rng.randrange(5, 120))).time() \
                    if rday == day and hour < 19 else time(rng.randrange(8, 18), rng.randrange(60), 0)
                n_tx += 1
                tx_rows.append({
                    **row, "Date": rday.isoformat(), "Time": rtime.strftime("%H:%M:%S"),
                    "Gross Sales": money(-gross), "Discounts": money(-disc), "Net Sales": money(-net),
                    "Tax": money(-tax), "Tip": money(-tip), "Total Collected": money(-total),
                    "Card": money(-total if tender == "card" else 0), "Cash": money(-total if tender == "cash" else 0),
                    "Square Gift Card": money(-total if tender == "gift" else 0),
                    "Cash App": money(-total if tender == "cashapp" else 0), "Fees": money(0),
                    "Net Total": money(-total), "Transaction ID": f"TX{n_tx:07d}", "Event Type": "Refund",
                    "Refund Reason": rng.choice(REFUND_REASONS), "Deposit ID": "",
                })
                for name, cat, qty, g, d in lines:
                    item_rows.append({
                        **item_rows[-1], "Date": rday.isoformat(), "Time": rtime.strftime("%H:%M:%S"),
                        "Category": cat, "Item": name, "Qty": str(-qty), "Gross Sales": money(-g),
                        "Discounts": money(-d), "Net Sales": money(-(g + d)), "Tax": money(-(g + d) * TAX_RATE),
                        "Transaction ID": f"TX{n_tx:07d}", "Event Type": "Refund",
                    })
        day += timedelta(days=1)
    return tx_rows, item_rows


def _write(path: Path, columns: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def write_fixtures(data_dir: Path) -> Path:
    """Write the monthly CSVs to data_dir/transactions and data_dir/items (the layout the app reads)."""
    rng = random.Random(SEED)
    tx_rows, item_rows = generate(rng)

    # Data-quality cases ------------------------------------------------------------------
    tx_rows.append(dict(tx_rows[1000]))                       # exact duplicate payment
    bad = dict(tx_rows[2000]); bad["Date"] = "not a date"     # noqa: E702
    bad["Payment ID"] = "PAY-BADDATE"
    tx_rows.append(bad)

    tx_dir, it_dir = data_dir / "transactions", data_dir / "items"
    tx_dir.mkdir(parents=True, exist_ok=True)
    it_dir.mkdir(parents=True, exist_ok=True)
    for m_start, m_end in _month_starts(START, END):
        period = f"{m_start.isoformat()}-{m_end.isoformat()}"
        in_month = lambda r: r["Date"][:7] == m_start.isoformat()[:7]  # noqa: E731
        tx_m = [r for r in tx_rows if in_month(r)]
        if m_start == START.replace(day=1):
            tx_m.append(bad)  # the unparseable-date row lives in the first file
        _write(tx_dir / f"transactions-{period}.csv", TX_COLUMNS, tx_m)
        _write(it_dir / f"items-{period}.csv", ITEM_COLUMNS, [r for r in item_rows if in_month(r)])

    # The same month exported twice (browser adds " (1)"): must be skipped, not double-counted
    dup = "2025-03-01-2025-04-01"
    (tx_dir / f"transactions-{dup} (1).csv").write_bytes((tx_dir / f"transactions-{dup}.csv").read_bytes())
    return data_dir


if __name__ == "__main__":  # python tests/fixtures/square_fixtures.py OUT_DIR  -> inspect or load in the app
    import sys
    out = write_fixtures(Path(sys.argv[1] if len(sys.argv) > 1 else "data"))
    print(f"wrote fixtures to {out.resolve()}")
