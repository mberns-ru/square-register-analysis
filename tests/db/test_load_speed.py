"""Loading a business's saved data: correct with Supabase's 1000-row pages, and how long it takes (printed)."""

from __future__ import annotations

import time

from services import dataset


def test_loading_all_saved_months(saved, capsys):
    t0 = time.perf_counter()
    ds = dataset.load_business_dataset(saved["client"], saved["business_id"])
    elapsed = time.perf_counter() - t0
    with capsys.disabled():
        print(f"\n[load speed] {len(ds['tx']):,} transactions + {len(ds['items']):,} items in {elapsed:.2f}s")
    assert len(ds["tx"]) > 25000 and len(ds["items"]) > 40000
