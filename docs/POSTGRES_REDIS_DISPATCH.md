# PostgreSQL + Redis GEO dispatch (isolated synthetic integration)

Issue #186, migration 006. This is a trusted non-HTTP harness, not a release or
Railway configuration. Existing fixture-only PostgreSQL and SQLite demo requests
remain unchanged. No external routing or live payments, accounts or GPS.

## Authority and failure handling

- A passenger's authenticated REQUESTED ride can bind one immutable catalog
  pickup and explicit NEARBY or SCHEDULED mode. Only a current authenticated
  eligible driver can enable short-lived consent and online leases. Renewing
  rotates the PostgreSQL epoch; revocation clears consent before best-effort
  cache removal. No location coordinates are persisted to PostgreSQL.
- Redis GEO stores bounded simulated observations. A bounded authoritative
  snapshot filters cache hints; a fresh PostgreSQL transaction locks ride and
  candidate driver and checks principal, lease epoch, phase, time window,
  capacity, ready vehicle, holds and active trips. Cache I/O is never under
  a PostgreSQL lock. Invitations, offers and holds are guarded in the database;
  the durable provenance records the source and epoch, not coordinates.
- Migration 006 exposes the volatile SQL predicate
  `driver_dispatch_blocked(driver_id, vehicle_id)` for the separately
  reviewed compliance migration (#191). A NULL vehicle checks driver-wide
  holds; a concrete vehicle checks both scopes. Only an explicit false
  authorizes a candidate. The default predicate is false until the compliance
  migration replaces it; that migration must serialize hold changes and
  revoke discovery authority under the same driver lock. A blocked vehicle
  does not prevent dispatch using another eligible vehicle. A candidate-local
  RG001 rejection rolls back only that candidate and its evidence; unexpected
  database errors still roll back the entire batch.
- Missing, stale or unavailable Redis is not evidence of proximity. Only
  explicitly scheduled requests at least one hour ahead may use a bounded
  SQL schedule search, separately labeled SCHEDULED_DB. Results are counts
  rather than driver identity or coordinates. No automatic booking.
- Holds invalidate online authority atomically. A committed hold remains valid
  even after cache loss; phase-skipped rides make no discovery/route queries.
  A released or completed trip cannot automatically restore online consent.
  The existing pickup PIN, payment authorization, completion and balanced
  synthetic capture journal remain authoritative.
- Discovery hints are bounded to 32 invitations per call, 30 km and existing
  Redis limits; the SQL snapshot is capped at the Redis namespace member
  limit. Stale cache may remain until TTL; durable guards deny it immediately.

## Tests and rollout

Use a throwaway PostgreSQL 16 database named rideguru_test on localhost and
a local Redis-compatible executable. Use a random test-only password, never
a shared or Railway database. Set both REQUIRE flags and the local DSN/binary:

```sh
RIDEGURU_REQUIRE_PG_TESTS=1 RIDEGURU_REQUIRE_REDIS_TESTS=1 \
  RIDEGURU_TEST_PG_DSN=... RIDEGURU_TEST_REDIS_BIN=... \
  python -m unittest discover -s tests -p 'test_pg_redis_dispatch.py' -v
```

The combined suite fails if either required service is missing. Separate
existing PG and GEO suites must also pass. The general suite can skip the
mixed-service tests in the absence of both services; mandatory combined CI
requires a separately approved change, as do production HTTP/API integration,
provider/identity/payment adapters, operational privacy review, load testing,
and durable cache cleanup/retry. This increment uses a bounded discovery
snapshot, not a production-scale query plan or verified million-ride benchmark.
RustGIS is optional future offline/admin analytics, not a dispatch dependency.

Rollback before release: revert the adapter/feature wiring (none at present).
Do not rewrite applied migration checksums or erase booking/ledger history;
retain additive schema and use a new reviewed forward migration if necessary.
Disposable integration test schemas may be dropped by their isolated harness.
