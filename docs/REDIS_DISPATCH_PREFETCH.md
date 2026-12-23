# Redis GEO synthetic dispatch bridge (#173)

This follow-on of #167 allows the existing CommunityMarket dispatcher to consume
a Redis-derived candidate hint with its existing H3/ordinary dispatch interface.
The default market remains unchanged. No environment variable enables a public
Redis runtime. This is not operational GPS, a real-time assignment engine, or
a production scale/cost claim.

## Integration contract

1. Trusted simulator supplies independently consented synthetic observations to
   the existing Redis GEO presence adapter. Its current availability version,
   scoped discovery consent and authoritative eligibility must remain valid.
2. For an existing REQUESTED or RECOVERY_PENDING catalog request, copy the
   trusted ride/availability under appropriate state synchronization, release
   any market/DB transaction, then call RedisDispatchProximity.prepare. This
   makes one bounded GEO read. Pass a plain in-process discovery-consent registry,
   not ride-sharing consent or a network-backed mapping.
3. Install the completed snapshot through the trusted internal
   CommunityMarket._install_redis_dispatch_snapshot hook. Partition is local:
   recheck ride identity, version, pickup catalog origin, phase, current
   availability version and expiry, independent scoped current consent, and
   the Redis member's actual lease timestamp. A snapshot expires after at most
   five seconds and never after a candidate's shorter Redis lease. The market
   excludes assigned/in-progress driver locations from discovery hints while
   preserving eligibility for their legitimate future bookings.
4. Existing invitation selection evaluates every residual driver, preserving
   the existing schedule, preference, tenant, blocking, eligibility and fair
   invite order. Cache failure or stale/denied consent does not manufacture a
   booking or deny a legitimate future booking. No Redis I/O happens during
   partition. No new discovery reads for ASSIGNED, IN_PROGRESS or completed
   phases. Removal/version invalidation continues to use the #167 API.

Snapshot diagnostic fields remain internal aggregate counts/source only, never
driver identifiers or locations. Revocation of discovery consent removes the
entry from the simulator's registry; do not reuse old versions. A Redis loss
after a successful prefetch may leave a bounded, still-authorized hint until
its five-second/individual lease deadline; it never grants assignment rights.
Production orchestration must supply current authoritative consent and online
state, handle revocation, use private Redis networking, and attach snapshot
preparation to actual work outside the transaction. No automatic wiring to
HTTP/persistent storage, live GPS, map tiles or safety tracking yet.

## Evidence and rollback

Run existing `tests/test_redis_geo_presence.py` with
`RIDEGURU_REQUIRE_REDIS_TESTS=1 RIDEGURU_TEST_REDIS_BIN=/path/to/valkey-server`
and pinned Redis/H3 clients. Actual service starts on loopback only; tests use
fixture locations, a random password and disposable state. Added tests trace
real prefetch -> actual market candidate selection, lease/consent/availability/
request-version expiry and failure cases, and count GEO operations: one during
preparation, zero during dispatch or after assignment/start/completion. Cache
and authorization errors preserve the old eligibility policy. Clear the
internal snapshot or revert code to restore the original H3 path; no schema
or finance changes. Runtime dispatch and client map suppression still require
separately coordinated integration and release review.
