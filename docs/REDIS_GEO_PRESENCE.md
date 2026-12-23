# Redis GEO presence and navigation budget — synthetic increment 1

Proposal #167. This is an **isolated backend candidate adapter and policy**,
not yet wired into SQLite, PostgreSQL, HTTP, rider UI, driver UI or Railway.
No production coordinates, destinations, credentials, paid SDK or services.

## Model and resource limits

- Use Redis-compatible GEOADD and GEOSEARCH for nearby discovery, one
  geospatial sorted set per synthetic scope. One expiry sorted set tracks
  per-driver leases (Redis GEO members cannot have individual key TTLs).
  Another sorted set and hash store bounded availability-version/timestamp
  watermarks, including revocation/assignment tombstones. One atomic Lua
  script per update, removal or query, with a common cluster hash tag.
- Server clock bounds location lifetime to the earlier of consent expiry and
  60 seconds from observation. Future/stale observations rejected. A newer
  observation must have a current authoritative availability version; a
  tombstoned epoch cannot reappear. Watermarks retained up to five minutes,
  reaped in bounded batches of 128, and inactive namespace keys expire.
  10,000 watermarks/namespace, query radius 1–100,000 m, up to 64 returned
  candidates with bounded overfetch of 4x. Never use an incomplete cache as
  full inventory or a ride guarantee. Redis GEO distance is approximate
  spherical proximity, not road ETA; quantization/radius boundaries can
  differ from H3's exact-filter baseline; preserve authoritative fallback.
- Server-only `authorize(driver, version)` on every write and read must
  verify current scope, consent/availability, eligibility, occupancy and
  applicable ride restrictions against durable state; recheck within the
  durable booking transaction. Read-side error returns REDIS_UNAVAILABLE,
  not partial results; absent namespace or detected partial key eviction is also
  unknown rather than a claim of zero drivers; recovery requires fresh observations.
  No raw GPS trail, coordinates in returned candidate lists, or credentials
  in diagnostics. Cache keys alone never authorize offers or assignment.
- Remove an assigned driver from discovery when the authoritative state
  changes, even before pickup. During ASSIGNED, pickup tracking/routing can
  remain enabled. After verified PIN and IN_PROGRESS: no discovery, pickup
  polling or automatic routing refresh; maintain ride status and separately
  reviewed minimal ride-scoped consented safety/location/incident controls.
  Re-enter only with fresh consent/current availability and newer version
  after completion/cancel. Unknown phase fails closed on costly operations
  and retains safety need. The policy does not perform GPS, tracking, safety
  alerts, routing, or modify any client yet.
- Pure synthetic URL builder opens a catalog zone centre in Google Maps
  only for an explicitly consenting driver and assigned/in-progress phase;
  no API key, embedded SDK, network call, real address, auto launch or
  passenger identifier. The trusted server must derive the authorized
  next stop; actual mobile/button and data disclosure require review.
  Google navigation never changes RideGuru ride status or completes a ride.

## Reproduce real-service tests

Test binary: Valkey 8.1.0 (Redis-compatible BSD-3-Clause source,
https://github.com/valkey-io/valkey/tree/8.1.0, commit
`67c8683792fc9ab7e295f833478eca180c5e4691`). Install/build the pinned server
for the local test host; no global services, billing, or public ingress.

    python -m pip install -r requirements-redis.txt h3==4.3.1
    RIDEGURU_TEST_REDIS_BIN=/path/to/valkey-server RIDEGURU_REQUIRE_REDIS_TESTS=1 python -m unittest discover -s tests -p test_redis_geo_presence.py -v

The test harness launches a throwaway server bound to 127.0.0.1 on a random
port, random password, no snapshot/AOF, no configured or existing Redis
service, and terminates it on completion. The default unit suite does not
require the optional server; real service tests skipped without the explicit
test binary are not passes.

Dec 23 development evidence: compiled actual Valkey 8.1.0 from pinned source,
redis-py 5.2.1 and H3 4.3.1. All 11 tests passed (8 actual server cases and 3
boundary/policy cases). Real GEO ordering/scope, H3 interior candidate match,
out-of-order/atomic assignment race, expiry, bounded watermark cleanup,
unknown authority and whole/partial cache eviction, phase/consent behavior. Synthetic workload
of 1,000 driver writes and 2,000 **sequential** bounded queries: exactly 3,000
EVAL calls, p95 query 0.898 ms, elapsed 1.03 seconds. Server total
`used_memory` 3,234,760 bytes includes prior disposable fixture namespaces,
not incremental per-driver memory. No post-start discovery calls in the
policy harness. It is **not** a throughput/production cost guarantee or a
test of 2,000 concurrent clients, actual GPS streams, map calls or full app.

## Remaining gates

Coordinate shared runtime/API changes with #131, #132, #148, #162 and #54.
Next integrate authoritative availability/assignment transitions and
PostgreSQL revalidation, version/identity mapping, scoped pre-pickup and safety
telemetry, navigation UI, explicit destination changes/return-to-app tests,
real app request counters and concurrency/reconnect benchmarks. Add separately
reviewed mandatory Redis CI job; local suite evidence above is real but
general CI skips the fixture server unless configured. Redis outage must
never permit assignment or falsely report driver location. Do not provision
Railway Redis, public URLs or production tracking under this increment.
Rollback: unused module/policy; retain existing app and dispatch. Dispose only
of the test namespace/process. No third-party data calls.
