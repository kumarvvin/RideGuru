# P1a — PostgreSQL reservation storage (development draft)

Proposal #31. This is the first deliberately isolated production-architecture
increment, not a completed production database or a new app release. The
working local web pilot continues to use SQLite. Source is original; see the
[Namma Yatri reference register](MOBILITY_REFERENCE_REVIEW.md) for the
rider/provider separation, durable booking and offer workflow, and storage
patterns. No upstream source copied. The implementation follows PostgreSQL
[range exclusion constraints](https://www.postgresql.org/docs/16/rangetypes.html#RANGETYPES-CONSTRAINT)
and [transactions](https://www.psycopg.org/psycopg3/docs/basic/transactions.html).

## What is implemented

- Versioned, checksum-checked migration with a transaction-level migration
  lock. Unknown schemas or altered applied migrations fail closed.
- Normalized indexed riders, drivers, rides, dispatch invitations, offers,
  pre-payment synthetic reservations, command receipts, audit events and outbox.
- Row-locked ride and driver eligibility checks; exact offered fare and
  version captured in the reservation; unique active reservation per ride
  and GiST exclusion of overlapping driver blocked windows. Half-open intervals
  allow adjacent windows only if the trusted planner already included all
  travel, turnaround and safety buffers.
- Scoped private offers; eligibility, capacity, availability and offer expiry
  checked again before reservation. Release/cancel frees the active block;
  a reopened ride increments version and requires new invitations/offers.
- Atomic state/audit/outbox/command receipt, UUID idempotency plus canonical
  request fingerprint. Same key and changed input fails; retries of successful
  commands return the original receipt (not a fresh state read).
- Rider-scoped keyset pagination with deterministic timestamp/UUID ordering.
  Index-friendly query; actual million-row query performance not measured.

## Run the separate test suite

For a **disposable local-only** database, Docker example (Windows PowerShell or
bash), after installing Docker locally:

    docker run --rm -d --name rideguru-pg-test -p 127.0.0.1:5432:5432 -e POSTGRES_DB=rideguru_test -e POSTGRES_USER=rideguru_test -e POSTGRES_PASSWORD=synthetic-only postgres:16
    python -m pip install -r requirements-postgres.txt

Wait for readiness using `docker exec rideguru-pg-test pg_isready -U rideguru_test -d rideguru_test`.
In PowerShell:

    $env:RIDEGURU_TEST_PG_DSN = "postgresql://rideguru_test:synthetic-only@127.0.0.1:5432/rideguru_test"
    $env:RIDEGURU_REQUIRE_PG_TESTS = "1"
    python -m unittest discover -s tests -p "test_postgres_reservations.py" -v
    docker stop rideguru-pg-test

The test runner requires the dedicated database name and loopback host; a new
random test schema per test is removed afterward. No live data or credentials.
The separate GitHub Actions job must use a real PostgreSQL 16 service and fails
if the integration suite cannot run. Running without a DSN intentionally skips
the integration cases; this is not proof that PostgreSQL works.

## Verified evidence

On December 17, 2026, [the PostgreSQL CI integration job](https://github.com/kumarvvin/RideGuru/actions/runs/50154003689/job/154658898998) passed all 14 tests, including 12 service-backed tests and two boundary tests. This covers transaction races, expiration, scope, migration checks, rollback, restart/replay and pagination; it is not a load or production-security proof. The original 145 local community tests also passed.

## Remaining P1 work and boundaries

The store is deliberately not wired into the pilot/API, has no public endpoint,
no authentication mechanism, no dispatch invitation writer beyond trusted test
fixtures, no approved fare policies, no trip fulfillment or payment hold
expiry/payout and no real money. Test holds require explicit release/cancel;
this is not a production timed reservation or an assurance of transportation.
No actual location, address, rider name or vehicle information is stored.
A future adapter must authenticate principals, authorize each operation and
revalidate domain rules (including vehicle/baggage, route, safety and scheduling
buffers). Driver verification, active-trip protection, expiry/lease recovery,
complete locked quote/fees and reassignment parity remain pending.
The outbox is durable but has no production delivery worker or retry lease yet.
Migration and runtime DB credentials/privileges, RLS/tenant threat model,
connection pooling, retention, backup/restore, ledger, complete contract parity,
load tests with one million ride records, observability and independent approval
remain gates. Do not activate a new storage backend until these are verified.
