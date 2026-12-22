# H3 dispatch candidate adapter — #148 (local synthetic, read-only)

Existing `backend/return_routing.py:zone_index` already produces H3 zone metadata
for the return advisory; it remains unchanged. The new `backend/h3_candidates.py`
prepares a bounded opt-in proximity index over a **synthetic, authorized and
consented availability snapshot**. No endpoints, schema, invitations, assignment,
pricing, tracking or UI are modified. The current dispatcher is still the default.

## Actual dependency and provenance

- Uber H3 Python bindings, https://github.com/uber/h3-py, released package
  `h3==4.3.1` (Apache-2.0); exact optional pin in `requirements-h3.txt`.
  Install with package manager, not vendored source. See upstream LICENSE and
  the wheel's included license notices. H3 core is included by the binding;
  verify wheel/platform security, dependencies and notices on future upgrades.
- RideGuru adapter, tests and benchmark are original AGPL-3.0-only code, no
  proprietary Uber UI, data or matching implementation copied.

    python -m pip install -r requirements-h3.txt
    python -m unittest discover -s tests -p "test_h3_candidates.py" -v
    python -m scripts.benchmark_h3_candidates --drivers 5000 --queries 30000

## Interface and safety

A trusted backend caller supplies `Observation` rows from the already authorized
scope with independent marketplace-consent evidence, expiry, observation time,
availability and synthetic coordinates (only SIMULATOR accepted). The constructor
validates records, rejects duplicate IDs, bounds the input to 10,000 rows and
builds resolution-8 H3 cell buckets when explicitly enabled. No persistence,
external network or real device GPS. H3 cell identifiers and transformed points
are internal, not anonymized data and never returned to clients.

`query(scope=..., lat=..., lon=..., radius_m=..., now=..., authorize=...)` performs
a spherical proximity query (1–100,000 metres), not road distance, ETA, rate or
eligibility. Scope is checked and the caller must supply the live authoritative
authorization predicate. It must enforce current consent/revocation, location
version and freshness, business/tenant scope, existing preferred-driver/round
priority, driver availability and eligibility, trip/vehicle/luggage requirements,
block/release rules and schedule/repositioning. Build and query on the same
authorized versioned snapshot, rebuild on changed consent, position or availability,
and revalidate on any later booking/assignment via existing transactional commands.
Snapshot and observation freshness expire within 60 seconds in this local experiment.
An expired or oversized snapshot raises rather than returning a misleading partial
answer. No consent may be inferred from assigned-trip tracking.

H3 buckets include all intersecting neighboring cells through conservative
unit-sphere point-bounding boxes and sorted axis intervals (a lower distance bound).
Exact distance filtering is identical to the deterministic full snapshot scan;
no assumed H3 cell radius/grid ring, so boundary, pentagon, polar and antimeridian
points are tested. A disabled/missing/failing H3 library uses the exact local scan;
source and number of examined points are explicit. Authorization errors propagate;
no partially authorized response. Missing coordinates are not fabricated.
The comparison mode checks identical IDs against the full scan. Neither proximity
mode is the same as the existing non-geographic dispatch candidate pool: drivers
without fresh consent/location, future reservation and preferred-driver logic may
not have meaningful current proximity. **Never suppress those drivers or shrink
an existing offer audience on the basis of an incomplete snapshot.**

This PR intentionally does not modify the shared market dispatcher, business/auth
modules, or APIs because Claude has overlapping passenger PRs. A later coordinated
integration must produce authoritative scoped snapshots, invalidate on updates,
retain normal dispatch when proximity is unavailable/irrelevant, and run
cross-feature tests before enabling this as a live dispatch aid. No PostgreSQL/
Redis/real GPS/provider changes here. Rollback: do not use the optional adapter;
removing the added files restores the original behavior.

## Local evidence

Verified base main e1ada94814199ad499e2ede7cefde557bf4f389d.
A separate local working directory reconstructed applicable backend/test files
from the exact GitHub commit (direct git HTTPS clone failed certificate validation).
Python 3.12.16, h3 4.3.1 installed locally, no paid API. Actual adapter tests: 9
passed (including real H3 boundary, pole/pentagon/wraparound, fallback and existing
CommunityMarket eligibility, business restriction, overlapping confirmed assignment,
consent/freshness and fare preservation). Fallback suite without optional package:
4 pass, real-H3 tests skip; this does not count as a full pass. Selected existing
regressions: 93 passed across test_community_market, test_community_return,
test_community_recovery, test_driver_business, test_schedule_buffers,
test_quote_parity, test_return_net and test_driver_statement. Full repository and
browser/device suites not run locally; CI review required, do not treat as pass.

Actual benchmark (seed 148, artificial Houston-area rectangle, 5,000 candidate
drivers, 30,000 searches with mixed 1/2/5 km radii, synthetic predicate, constant
snapshot time; local execution not concurrent real ride throughput):

| Metric | Full scan | H3 index |
|---|---:|---:|
| Results mismatch (all 30,000 queries) | 0 | 0 |
| Examined driver points | 150,000,000 | 552,802 |
| p50 query milliseconds | 0.9706 | 0.2314 |
| p95 query milliseconds | 2.8169 | 1.0688 |
| Total query milliseconds | 38,697.17 | 12,083.69 |

Index build 73.92 ms, 475,735 cumulative matched IDs. Results depend on distribution,
radius, hardware and callback cost; benchmark excludes database/storage, HTTP,
actual pricing/dispatch policy cost and location refresh, so it is not a
30,000 completed ride/month capacity certification. Compare current behavior on
actual integration before enabling opt-in. The adapter is ready for review and
follow-up runtime wiring, not a production dispatch switch.
