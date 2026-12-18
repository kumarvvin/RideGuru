# v0.8 draft — durable local booking and dispatch

Proposal [#8](https://github.com/kumarvvin/RideGuru/issues/8), stacked on
[return-advisory PR #7](https://github.com/kumarvvin/RideGuru/pull/7).
Still synthetic, no deployment or spending. See [local test guide](LOCAL_TEST_GUIDE.md).

## Traceability and reference

Master v5.0 and the incremental development plan v0.8; REF-04 schedule locks,
REF-19 durable notification/audit, and related dispatch, safety and eligibility
requirements. This advances, but does not complete, those capabilities.
Reference Namma Yatri at pinned revision
[37680c20](https://github.com/nammayatri/nammayatri/tree/37680c20dc90fdb775c93dfea6fa1d3df87b2433):
[architecture](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/docs/backend/01-architecture-overview.md),
[ride flow](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/docs/backend/06-ride-flow.md),
[external integrations](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/docs/backend/13-external-integrations.md).
Prior reference review of Confirm/Cancel/DriverPoolUnified and backend architecture
informed keeping search/availability, consent, confirmation, lifecycle and external
effects separate. Independent Python implementation, no imported upstream source,
no claim of equivalent full functionality. Unlike upstream deployment, one local
SQLite database and explicit synthetic review are designed for zero-cost testing.

## Implemented

- SQLite schema version 1, fail closed on unknown schema; atomic write
  transaction for business checks, state, idempotency, audit and outbox. Every
  request reloads current state; concurrent local connections serialize writes
  (including booking/assignment). JSON codecs preserve typed invite expiry,
  sets and compound idempotency keys, without pickle. Append-only audit records
  in app behavior, unique event IDs, local outbox and an idempotent mock sink.
- Consented driver availability until a specified time, per-driver ownership and
  optimistic version / repeat request checks. Availability must cover expected
  pickup and trip duration; going offline or expiring closes new invitations and
  active offers, not existing confirmed assignments. Approved demo profiles start
  available solely for testing. Eligibility still rechecked at acceptance.
- Dispatch rounds per pickup or replacement search generation: initial search,
  ten-minute cooldown and at most two retries; no new retry while live candidates
  remain or when pickup passes. Changed pickup, released assignment start a
  new generation. Manual reviewer retry uses the same bound; explicit maintenance
  API and default local 30-second worker; reviewer-only progress and aggregate
  mock event counts. No guarantee of a real backup; UI surfaces support required.
- Local test isolation and HTTP restart smoke. Database directory excluded from
  source; no API provider, cloud expense or hidden fee changes.

## Deliberate gaps

This small capped sandbox loads current entity rows into memory inside each SQLite
transaction, not production geospatial/index-based dispatch. Indexed columns
prepare next steps but indexed query-based candidate selection, schema migrations
beyond v1, retention, recovery backups, row-level production auth, encryption,
production-grade outbox consumers and real incident support remain to be implemented.
Outbox mock delivery is atomic only because sink is in the same database; no
distributed exactly-once claim. No real payment or cancellation compensation
accounting (policy deferred by user), billing provider, real discounts, expenses,
or funding decisions. No true GPS, notification, app store or flight/route adapters.
Synthetic review threshold and former modeled fees are not policy.

## Evidence

54 community tests, including ten new persistence/availability tests; HTTP smoke
verifies restart and outbox. Python compile and JavaScript syntax verification.
Full historical suite: 166 pass / one blocked by absent optional boto3.
No UI browser interaction test or AWS deployment performed. Independent scope/code
review and CI checks required before merge; no self-approval.

Next: use a durable append-only simulated financial ledger (no real money), then
community governance and passenger/driver safety (PIN, status, incident handling,
access controls). Continue each unimplemented requirement through traceable
acceptance criteria and independent reviews.
