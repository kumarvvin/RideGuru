# SPDX-License-Identifier: AGPL-3.0-only
"""Reproducible local synthetic proximity-only benchmark, not app load testing."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import random
from statistics import median
from time import perf_counter

from backend.h3_candidates import CandidateIndex, Observation, MAX_ROWS


def run(drivers, queries, seed):
    import h3
    rng = random.Random(seed)
    now = datetime(2026,12,22,15,tzinfo=timezone.utc)
    scope = "synthetic-benchmark"
    # Artificial Houston-area points distributed within a rectangle; not measured GPS.
    def point():
        return (29.4 + rng.random()*.8, -95.9 + rng.random()*1.0)
    rows = [Observation(str(i), scope, *point(), now, now+timedelta(minutes=1), True)
            for i in range(drivers)]
    points = [(*point(), rng.choice([1000, 2000, 5000])) for _ in range(queries)]
    t = perf_counter()
    index = CandidateIndex(rows, scope=scope, now=now, enabled=True)
    build_ms = (perf_counter()-t)*1000
    samples = {"index": [], "baseline": []}
    examined = {"index": 0, "baseline": 0}
    total_matches = 0
    def allowed(d):
        return int(d)%10 != 0  # synthetic permission/eligibility placeholder
    for lat, lon, radius in points:
        args = dict(scope=scope, lat=lat, lon=lon, radius_m=radius, now=now, authorize=allowed)
        t = perf_counter()
        indexed = index.query(**args)
        samples["index"].append((perf_counter()-t)*1000)
        t = perf_counter()
        baseline = index.query(**args, baseline=True)
        samples["baseline"].append((perf_counter()-t)*1000)
        if indexed.source != "H3" or indexed.drivers != baseline.drivers:
            raise RuntimeError("H3 unavailable or parity failed")
        examined["index"] += indexed.examined
        examined["baseline"] += baseline.examined
        total_matches += len(indexed.drivers)
    print(json.dumps(dict(h3_version=h3.__version__, seed=seed, drivers=drivers, queries=queries,
        build_ms=round(build_ms,3), matched_ids=total_matches, mismatches=0,
        total_examined=examined,
        latency_ms={k:dict(p50=round(median(v),4),p95=round(sorted(v)[int(.95*(len(v)-1))],4),
                           total=round(sum(v),2)) for k,v in samples.items()},
        limitation="In-memory synthetic proximity-only queries; fixed snapshot time, not full ride throughput."),
        indent=2))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drivers",type=int,default=5000)
    parser.add_argument("--queries",type=int,default=30000)
    parser.add_argument("--seed",type=int,default=148)
    args=parser.parse_args()
    if not 1<=args.drivers<=MAX_ROWS or not 1<=args.queries<=100000:
        parser.error("Invalid benchmark size")
    run(args.drivers,args.queries,args.seed)
