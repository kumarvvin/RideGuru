#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Customer search timing for one driver business with N synthetic relationships (#116).

In-memory market only: this measures the search code, not storage. Usage:
    python3 scripts/business_benchmark.py [customers] [runs]
"""
import statistics
import sys
import time
import tracemalloc
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.community_market import DEMO_ACTORS, CommunityMarket  # noqa: E402


def main(n=2000, runs=200):
    now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
    m = CommunityMarket(lambda: now)
    actor = DEMO_ACTORS["driver-a"]
    m._businesses[actor[0]] = {"name": "Example Cars", "version": 1}
    for i in range(n):
        rider = f"synthetic-rider-{i:05d}"
        m._customers[actor[0] + "|" + rider] = {"driver": actor[0], "rider": rider, "joined_at": now.isoformat(),
                                                "note": "", "tags": ["airport"] if i % 10 == 0 else [], "version": 1}
    cases = {"first page": {"query": "", "after": None}, "middle page": {"query": "", "after": f"synthetic-rider-{n // 2:05d}"},
             "tag search": {"query": "airport", "after": None}}
    for name, body in cases.items():
        times = []
        tracemalloc.start()
        for _ in range(runs):
            t = time.perf_counter()
            m.dispatch("POST", "/business/customers/search", actor, {**body, "limit": 50})
            times.append((time.perf_counter() - t) * 1000)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        times.sort()
        print(f"{name:12} p50 {statistics.median(times):6.2f} ms  p95 {times[int(runs * 0.95)]:6.2f} ms  peak {peak / 1e6:5.2f} MB")


if __name__ == "__main__":
    main(*(int(a) for a in sys.argv[1:3]))
