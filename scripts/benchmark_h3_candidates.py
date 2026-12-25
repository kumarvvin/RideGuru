# SPDX-License-Identifier: AGPL-3.0-only
"""Reproducible local synthetic proximity-only benchmark, not app load testing."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import random
from statistics import median
from time import perf_counter, process_time, sleep
from contextlib import contextmanager
from pathlib import Path
import subprocess
import tempfile
import tracemalloc
from uuid import uuid4

from backend.h3_candidates import CandidateIndex, Observation, MAX_ROWS

BENCHMARK_RADII_M = (1000, 2000, 5000)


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
    points = [(*point(), rng.choice(BENCHMARK_RADII_M)) for _ in range(queries)]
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


def benchmark_advisory(client, drivers, queries, seed, *, dispatch_radius=False):
    """Run against a caller-owned disposable Redis; no production endpoint."""
    import h3
    from backend.h3_dispatch_grid import H3DispatchGrid
    from backend.postgres_dispatch_presence import RADIUS_M
    from backend.redis_geo_presence import RedisGeoPresence, MAX_CANDIDATES

    if not 1 <= drivers <= MAX_ROWS or not 1 <= queries <= 100000:
        raise ValueError("Invalid benchmark size")
    rng = random.Random(seed)
    scope = "rg_test_" + uuid4().hex
    geo = RedisGeoPresence(client, scope=scope)
    def point():
        return 29.4 + rng.random() * .8, -95.9 + rng.random()
    positions = [(str(i), *point()) for i in range(drivers)]
    workload = [(*point(), rng.choice(BENCHMARK_RADII_M)) for _ in range(queries)]
    # Exercise at least one actual eligible nearby hit even on a sparse fixture.
    if drivers > 1 and queries > 1:
        workload[1] = (*positions[1][1:], 1000)
    authority = {key: 1 for key, *_ in positions}
    def current(key, version):
        return authority.get(key) == version
    def eval_count():
        return client.info("commandstats").get("cmdstat_eval", {}).get("calls", 0)
    modes = ("redis_only", "redis_plus_h3")
    samples = {mode: [] for mode in modes}
    cpu = dict.fromkeys(modes, 0.0)
    writes = refreshes = truncated = differences = missed = extra = 0
    untruncated_differences = matched = 0
    build_seconds = build_cpu = 0.0
    index_peak = cache_bytes = 0
    eval_start = eval_count()
    start = perf_counter()
    try:
        for n, (lat, lon, radius) in enumerate(workload):
            if dispatch_radius:
                radius = RADIUS_M
            # Refresh the exact same synthetic positions before any 60s lease
            # expires. Refresh, oracle and key-size instrumentation are outside
            # timings for both query modes. Fail rather than count stale results.
            if n == 0 or perf_counter() - seeded_at >= 25:
                seeded_at = perf_counter()
                now = datetime.now(timezone.utc)
                rows = [Observation(key, scope, a, b, now,
                                    now+timedelta(seconds=60), True)
                        for key, a, b in positions]
                for row in rows:
                    if geo.update(row, version=1, authorize=current) != "UPDATED":
                        raise RuntimeError("Disposable Redis fixture write failed")
                writes += drivers
                refreshes += 1
                t, c = perf_counter(), process_time()
                index = H3DispatchGrid(True).proximity(rows, scope=scope, now=now)
                build_seconds += perf_counter()-t
                build_cpu += process_time()-c
                # Independent allocation measurement: never time traced queries.
                tracemalloc.start()
                try:
                    measured = H3DispatchGrid(True).proximity(rows, scope=scope, now=now)
                    index_peak = max(index_peak, tracemalloc.get_traced_memory()[1])
                finally:
                    tracemalloc.stop()
                del measured
                cache_bytes = max(cache_bytes, sum(client.memory_usage(k) or 0 for k in geo.keys))
                if perf_counter()-seeded_at >= 25:
                    raise RuntimeError("Fixture refresh exceeded freshness budget")

            # Synthetic current policy (not actual DB business rules): a held
            # driver cannot be invited; periodically only a preferred driver
            # qualifies. Both paths recheck the same predicate.
            def allowed(key):
                return (int(key) % 10 != 0 and
                        (n % 13 != 0 or int(key) == n % drivers))
            as_of = datetime.now(timezone.utc)
            args = dict(lat=lat, lon=lon, radius_m=radius)
            exact_args = dict(**args, scope=scope, now=as_of, authorize=allowed)
            oracle = index.query(**exact_args, baseline=True)
            answers = {}
            for mode in (modes if n % 2 == 0 else modes[::-1]):
                t, c = perf_counter(), process_time()
                if mode == "redis_plus_h3":
                    hint = index.query(**exact_args)
                answers[mode] = geo.nearby(**args, limit=MAX_CANDIDATES,
                                           authorize=lambda k,v: current(k,v) and allowed(k))
                cpu[mode] += process_time()-c
                samples[mode].append((perf_counter()-t)*1000)
            if hint.source != "H3" or hint.drivers != oracle.drivers:
                raise RuntimeError("H3 exact-radius oracle mismatch")
            base, assisted = (answers[mode] for mode in modes)
            if (base.source != "REDIS_GEO" or assisted != base
                    or perf_counter()-seeded_at >= 60):
                raise RuntimeError("Redis unavailable, expired or advisory changed candidates")
            if any(not allowed(key) for key in base.drivers):
                raise RuntimeError("Current synthetic policy violated")
            truncated += int(base.truncated)
            matched += len(base.drivers)
            missing, additional = set(oracle.drivers)-set(base.drivers), set(base.drivers)-set(oracle.drivers)
            differences += int(bool(missing or additional))
            untruncated_differences += int(not base.truncated and bool(missing or additional))
            missed += len(missing)
            extra += len(additional)
        actual_evals = eval_count()-eval_start
        if actual_evals != writes+2*queries:
            raise RuntimeError("Unexpected Redis operation count; use an isolated server")
        return dict(seed=seed, drivers=drivers, queries_per_mode=queries, h3_version=h3.__version__,
                    redis_version=client.info("server").get("redis_version"),
                    query_radii_m=[RADIUS_M] if dispatch_radius else list(BENCHMARK_RADII_M),
                    redis_eval_by_mode=dict.fromkeys(modes, queries),
                    redis_refresh_writes=writes, refreshes=refreshes,
                    redis_namespace_peak_bytes=cache_bytes,
                    h3_index_peak_python_allocated_bytes=index_peak,
                    index_build_seconds=round(build_seconds, 6), index_build_cpu_seconds=round(build_cpu, 6),
                    query_cpu_seconds={k:round(v,6) for k,v in cpu.items()},
                    latency_ms={k:dict(p50=round(median(v),4),p95=round(sorted(v)[int(.95*(len(v)-1))],4))
                                for k,v in samples.items()},
                    redis_matched_hints=matched, redis_truncated_queries=truncated,
                    redis_oracle_difference_queries=differences,
                    redis_untruncated_difference_queries=untruncated_differences,
                    redis_missing_vs_exact=missed, redis_extra_vs_exact=extra,
                    projected_extra_client_cpu_seconds_per_million_queries=round(
                        (cpu["redis_plus_h3"]-cpu["redis_only"]+build_cpu)*1_000_000/queries,3),
                    advisory_changed_redis_results=0, h3_oracle_mismatches=0,
                    elapsed_seconds=round(perf_counter()-start,3),
                    limitation="Sequential paired synthetic hints, not PG/HTTP throughput. Redis is bounded and uses its own spherical/quantized distance. Differences are not automatically errors or safe candidates. H3 adds no Redis operations, but consumes application CPU and memory; no inferred savings, no new service or live GPS.")
    finally:
        client.delete(*geo.keys)


@contextmanager
def disposable_redis(binary):
    """Private Unix socket, no TCP listener, persistence or remote URL."""
    import redis
    with tempfile.TemporaryDirectory(prefix="rg_geo_bench_") as directory:
        sock = str(Path(directory) / "redis.sock")
        server = subprocess.Popen([binary, "--port", "0", "--unixsocket", sock,
                                   "--unixsocketperm", "700", "--save", "",
                                   "--appendonly", "no", "--dir", directory],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        client = redis.Redis(unix_socket_path=sock, socket_timeout=3)
        try:
            for _ in range(100):
                if server.poll() is not None:
                    raise RuntimeError("Disposable Redis server exited")
                try:
                    if client.ping():
                        break
                except redis.RedisError:
                    sleep(.05)
            else:
                raise RuntimeError("Disposable Redis server not ready")
            yield client
        finally:
            client.close()
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drivers",type=int,default=5000)
    parser.add_argument("--queries",type=int,default=30000)
    parser.add_argument("--seed",type=int,default=148)
    parser.add_argument("--redis-bin", help="Explicit local redis-server/valkey-server executable; starts a disposable server")
    parser.add_argument("--dispatch-radius", action="store_true",
                        help="Use the protected dispatch radius for every Redis/H3 query")
    args=parser.parse_args()
    if not 1<=args.drivers<=MAX_ROWS or not 1<=args.queries<=100000:
        parser.error("Invalid benchmark size")
    if args.dispatch_radius and not args.redis_bin:
        parser.error("--dispatch-radius requires --redis-bin")
    if args.redis_bin:
        with disposable_redis(args.redis_bin) as client:
            report = benchmark_advisory(client, args.drivers, args.queries, args.seed,
                                        dispatch_radius=args.dispatch_radius)
            print(json.dumps(report, indent=2))
    else:
        run(args.drivers,args.queries,args.seed)
