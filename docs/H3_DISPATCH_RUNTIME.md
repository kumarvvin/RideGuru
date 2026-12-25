# H3 runtime dispatch continuation (#148)

Synthetic local-only. The H3 adapter already merged in #152 is reused, not
reimplemented. This continuation connects it to the existing invitation
candidate workflow in CommunityMarket (including the authenticated pilot
subclass). No new HTTP endpoint, setting, account, location collector, API
response, schema, driver assignment, external resource or production feature.

## Runtime contract

Trusted **in-process simulator/fixture code only** can inject a bounded
snapshot using `market._set_dispatch_proximity(observations)`. Use
`backend.h3_candidates.Observation`, scope
`backend.dispatch_proximity.SYNTHETIC_SCOPE`, synthetic coordinates, source
`SIMULATOR`, aware observation time and explicit independent
marketplace-location consent expiry. Do not construct observations from an
active trip, from an HTTP payload, from a rider or driver's real address,
or merely because a driver is online. Data must originate from a trusted
isolated synthetic fixture, not from client-provided assertions of consent.
The default is off; no simulator is automatically installed.

When the actual invitation workflow runs:

1. Reuse the existing H3 candidate index (4.3.1) over an ephemeral snapshot.
   Search a 5 km radius about the existing illustrative pickup-zone centre;
   no exact address or driver ETA is calculated.
2. Exclude expired, unavailable, wrong-scope/source, stale, invalid, duplicate,
   or version-revoked observations from geographic discovery. Recheck current
   availability and its version. A change to availability invalidates the
   observation; replace the snapshot or clear it to revoke explicitly.
3. Evaluate the near partition first, **then all remaining drivers** using
   existing `_available` (verification, safety hold, vehicle/luggage fit,
   payment preference, block, schedule, business rules, etc.).
4. Restore the original sorted order before applying business preference and
   the existing stable invitation selection. Recheck eligibility at invitation,
   bid and accept using existing commands. A geographic match never means a
   driver can receive or accept a ride.
5. Keep only private in-memory aggregate diagnostics for synthetic tests
   (`source`, `nearby_count`, `examined`); no logs/API, raw coordinates or
   driver IDs persisted. Storage reload/cache replacement can discard the
   snapshot safely; no session, DB or Redis migration.

**Intentional limitation:** the radius is not currently a hard dispatch
requirement. Incomplete location-consent coverage and preferred/owned/future
rides need the residual scan. This integration does not reduce the number of
authoritative eligibility evaluations or change invitation priority, and is
not a production dispatch speedup. #152's isolated 30,000-query benchmark
measures proximity index work, not the integrated workflow. A future approved
dispatch change can use a real consented, versioned availability index and
measure full workload performance without sacrificing booking rights. Do not
use trip tracking as that source, H3 as anonymization, or H3 distance as a road
ETA.

Clear the snapshot with `market._set_dispatch_proximity(None)` or restart the
local market. Missing/invalid/expired snapshot, absent/broken dependency or
unknown route centre fall back to ordinary full eligibility discovery.
No change in business, fare, payment, safety, assignment, or current app
behavior when disabled. No live location collection or deployment approved.

## Verification

Exact main base: `8dacd3183f7473da13616b2a0fc3387ed34da952`.
Direct clone failed TLS certificate verification; reconstructed affected
backend and test sources from GitHub at the exact base and earlier verified
files, checked changed-file blob hashes. Python 3.12.16.

- Install optional H3: `python -m pip install -r requirements-h3.txt`.
- `python -m unittest discover -s tests -p test_dispatch_proximity.py -v`:
  **14 passed** with actual H3 4.3.1; without H3, 5 passed and 9 skipped
  (not passes). Includes actual authenticated pilot request, SQLite
  transaction and reopen, explicit consent/version/scope, missing dependency,
  stale/invalid replacement, ordinary/far/preferred driver coverage, cap/fair
  order parity, eligibility revalidation on accept, no diagnostic leakage.
- Selected existing regression suites: 165 tests passed
  (community market, pilot, driver business, pilot business, community
  return/recovery, rider blocks, quote parity, schedule buffers, h3 candidates,
  account deletion); a local archive-test import initially failed because
  the reconstruction omitted its benchmark script and API contract.
  After fetching both exact-base files, all 3 archive tests passed.
  Total 168 existing tests passed; no unresolved local test failure in these
  suites. Full repository/browser/device tests not run locally.
- Independent review, CI at actual PR head, overlapping-path reconciliation
  and separately approved operational changes remain required.

## #209: optional PostgreSQL/Redis advisory component

The isolated new H3DispatchGrid component reads the exact server startup
environment value RIDEGURU_H3_ENABLED: absent/0 = off, 1 = on, all other
values rejected. The disabled path consumes no snapshot, imports no H3 and
writes no state. Enabled proximity uses the existing CandidateIndex (with
its exact-radius filtering and explicit fallback source). It is an advisory
only and cannot filter out a candidate from Redis or authorize a booking.

Internal aggregate receives trusted isolated rg_test_ scope, current
pre-dispatch consented synthetic driver observations and synthetic request
observations for a bounded [start,end) window up to one hour ending no later
than now. Available supply is as of now, not historical tracking. It uses
resolution 8 followed by cell_to_parent(...,7), **not** a geometric polygon
containment claim. At most 10,000 input rows in each snapshot; conflicting
IDs, stale/future observations, wrong scope/source, expired consent and denied
current authorization are excluded. Capacity overflow and a missing or
failing H3 library give explicit unknown/degraded status and no partial
counts. Authorization exceptions propagate. Each cell's supply and demand
are independently suppressed below three (including zero); if both are
suppressed the cell is omitted. Output contains coarse cell IDs and counts
only. This is not anonymity; no public endpoint, arbitrary overlapping
query windows, historical GPS or real coordinates are authorized.

No secondary Redis index or additional Redis operations are introduced.
Mandatory disposable Redis test exercises the pinned real H3 adapter and
checks before/after cache contents and candidate parity, including current
revocation. Pure tests cover disabled library/data isolation, degraded
output, duplicate/invalid observations and real-cell boundaries when H3 is
installed. Run with requirements-h3.txt installed; a skip is not a geometry
pass. The module is intentionally not wired to the #202 profile yet. Use the
measurements below when reviewing any protected-runtime integration.


### Paired Redis + H3 advisory measurement

Run with the existing pinned H3 and Redis Python clients installed, and an
explicit local Redis/Valkey executable. The runner starts its own disposable
Unix-socket-only server without persistence or network listeners; it accepts
no remote URL. The previous in-memory-only benchmark mode is unchanged.

```sh
for n in 100 1000 10000; do
  python -m scripts.benchmark_h3_candidates --redis-bin redis-server --drivers "$n" --queries 30000 --seed 209
done
```

Use `--dispatch-radius` for a separate run at the protected dispatch radius
(`RADIUS_M`, currently 30 km). The default 1, 2 and 5 km workload remains
available for comparison. The larger radius tests the Redis candidate cap
with the same generated points and query locations. The JSON report records
the radii under `query_radii_m`.

```sh
python -m scripts.benchmark_h3_candidates --redis-bin redis-server --drivers 10000 --queries 30000 --seed 209 --dispatch-radius
```

Each mode sees the same seeded synthetic points, radii and changing
placeholder authority (including an only-preferred-driver predicate).
The H3-assisted mode computes an exact advisory but returns precisely the
same bounded Redis hint as the Redis-only mode. It does not add a second
cache/index or replace Redis with H3. Each pair is checked for identical
hints and each H3 answer against the full linear exact-radius oracle.
Report Redis truncation and differences from the oracle separately
(including untruncated differences): Redis uses a different spherical
radius and quantized coordinates; bounded cache results are not complete
authorization. This is not a test of real PostgreSQL business rules.

The runner refreshes the same snapshot before its 60-second lease expires;
a failed refresh, missing service, stale result, H3 oracle mismatch,
unexpected Redis operation count or changed advisory-mode result aborts.
Pairs alternate order, query timings exclude fixture refresh/build and the
oracle. Report p50/p95 wall time, process CPU (not Redis server CPU),
Redis key memory and EVAL counts, H3 index construction time and separately
traced Python peak allocation (not process RSS or native memory), refresh
writes and an extrapolation of incremental client CPU seconds per million
queries including index rebuild. This is a *projection*, not a cloud bill;
repeat on representative hardware before comparing resource costs. Redis
operations are unchanged by the advisory; no cost reduction is assumed.
Neither mode tests concurrent load, HTTP, PostgreSQL or trip throughput.

The mandatory real Redis CI runs 30 query pairs at each of two sizes. The
100-driver case exercises the mixed radii. The 400-driver case exercises
the dispatch radius and requires Redis truncation to occur. Both cases
require actual Redis and pinned H3, identical Redis hints with and without
H3, exact H3 oracle agreement and namespace cleanup.

### Codex Cloud benchmark results

Python 3.12.14, H3 4.3.1 and Redis 7.4.12, on an x86-64 Cloud instance with a
two-CPU quota. The mixed-radius runs use seed 209 and source commit
`059c844d96038eb0117458e1961326452d9ae717`. The 3,000 protected-radius pairs
used `19dd73a6bd60a79ad1220fc21ac8db720ba75c5b`, the same seed and fixture
generator, and the 30 km radius from the protected runtime base.

| Synthetic drivers | Paired queries | Radii (km) | Redis p50 / p95 (ms) | Redis + H3 p50 / p95 (ms) | Truncated Redis queries |
| ---: | ---: | :--- | ---: | ---: | ---: |
| 100 | 30,000 | 1, 2, 5 | 0.1108 / 0.3314 | 0.1296 / 0.3784 | 0 |
| 1,000 | 30,000 | 1, 2, 5 | 0.1608 / 0.3798 | 0.2248 / 0.5289 | 0 |
| 10,000 | 30,000 | 1, 2, 5 | 0.4222 / 1.6153 | 0.7924 / 2.7962 | 8,175 |
| 10,000 | 3,000 | 30 | 3.5332 / 6.9100 | 10.4340 / 19.3857 | 3,000 |

All 93,000 pairs returned identical Redis hints with and without H3. H3
matched the linear oracle in every query. Both modes used one Redis query
`EVAL` call per search. The 10,000-driver mixed-radius run refreshed the
fixture six times. Redis namespace memory peaked at 3,685,152 bytes and
traced Python allocation during H3 index construction peaked at 6,479,300
bytes. The projected incremental client CPU cost was 16.244, 72.242 and
565.608 seconds per million queries at the three mixed-radius sizes,
including rebuilds. In the 30 km run Redis reported truncation for every
query. The bounded hint differed from the exact set in 2,805 queries after
applying the fixture's authorization predicate. Truncation is a conservative
cache signal and can include requests where the authorized answer is still
complete. The added advisory did not expand the bounded hint.

Keep H3 off by default. The advisory adds client work while the current Redis
path stays authoritative. The measurements cover synthetic cache hints and
application overhead. Protected-runtime wiring and image acceptance remain open.
