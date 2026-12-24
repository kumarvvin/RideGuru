# PostgreSQL trip completion and gross capture journal (#181)

**Status:** isolated database development, stacked on #180 at
`34956756aa283076cd89cadc5280289f3f3729fd` (itself on #172). No production
schema, live provider, charge, settlement, HTTP/runtime wiring or Railway
changes. This is real PostgreSQL transaction logic exercised with fictional
records, not proof of a working payment provider or deployable ride service.

## Completion closes physical trip, not payment

Migration 005 adds `COMPLETED_TEST`, immutable `trip_completion`, and a
transactional `active_driver_trip` registry maintained from new `trip_start`
rows. Existing 004 starts are backfilled into the registry, with immutable
start rows preserved. The unique-driver active registry replaces the previous
lifetime unique-driver constraint. The startup guard checks active membership;
no concurrent second start while a ride is underway. Closing a completed
reservation removes its active marker in the same transaction and preserves
both start and completion history. The normal exclusion constraint still
protects held windows. A late-running trip can still overlap a future booked
window; backup dispatch/overtime scheduling is separate work.

`PostgresTripCompletion.complete_ride` rechecks authenticated linked driver,
current held reservation and exact ride version/phase, plus durable start and
active registry. It does not require a fresh payment at the end of an already
started trip, nor block physical closure after a driver's eligibility expires.
No actual device/location/dropoff verification is implemented. It stores
completion time, closes the reservation, updates payment status, advances ride
version, and inserts audit/outbox plus the idempotency receipt atomically.
Replays the prior response for the same key/payload, not a second completion.
Pre-start cancellation still invalidates PIN and sets VOID_REQUIRED; it may
never close an active trip. Deferred database constraints also reject a
partial completion or capture history insertion at commit. No history delete.

Payment states on completion:

- `CAPTURE_REQUIRED`: authorization still valid, **not captured**. Durable
  obligation awaiting a verified provider integration; completing the ride
  never invokes a provider or credits a payment.
- `CAPTURE_EXCEPTION`: authorization expired or no longer marked authorized;
  physical closure still succeeds. No automatic payment success or payout.
  Future recovery/reconciliation and reauthorization are separately reviewed.
- `CAPTURED_TEST`: only written with an immutable journal row recording trusted,
  separately verified sandbox/test capture evidence. Not settlement or payout.

`completion_status` is accessible only to the owning rider or assigned driver
with a current session. Reports fare, completion and actual stored payment
status; omits provider references. An idempotent completion retry may retain
its historical pending result after capture; the current read is authoritative.
No public endpoint or UI in this increment.

## Capture evidence and balanced journal

`TestCaptureEvidenceStore.record` is an internal-only persistence boundary; a
trusted future provider adapter must independently verify the signature, merchant
account/realm, amount/currency, successful capture, reference mapping and time.
A typed declaration is **not** provider verification and may not be accepted
from rider/driver requests. No card data, provider credentials or raw webhooks.
Exact completed reservation, authorization UUID, locked cents in USD and
unique opaque capture reference; capture instant must be at/after completion,
strictly before authorization expiry, and not in the future. A delayed event
with a valid original instant can be recorded later while CAPTURE_REQUIRED;
an early/unmatched/invalid/expired event is not silently accepted. Unmatched or
late external funds and provider charge/reversal exceptions need a future
reconciliation/recovery queue. No external capture request, retry or void yet.

One immutable `capture_journal` row represents the same amount on both sides
of an accounting entry, exposed by `capture_journal_entry` view:

| Account | Side | Amount |
|---|---|---|
| PROCESSOR_RECEIVABLE | Debit | gross locked fare cents |
| UNALLOCATED_RIDE_FUNDS | Credit | same gross fare cents |

The composite FK ties the journal to the prior exact authorization and amount;
the immutable row makes the two derived lines structurally balanced. It is a
gross holding entry, **not revenue, confirmed driver net earnings, settlement,
payout or an assumed commission policy**. Fees/taxes, allocation, provider
settlement/refund/dispute adjustments, multi-currency and user-facing receipts
require deliberate separate accounting policy and integration. Same-evidence
replay doesn't post twice; changed or reused reference rejected. Capture
journal, captured status and one audit/outbox event commit/rollback together.
An auth marked captured is immutable; a change must be a future explicit
compensating journal entry, not rewriting the original. The constraint guards
reject partial postings; a privileged database administrator could still
alter database objects, so least privilege and actual release controls remain
essential. No external network calls inside transactions.

## Evidence and rollback

    RIDEGURU_REQUIRE_PG_TESTS=1 RIDEGURU_TEST_PG_DSN=... python -m unittest discover -s tests -p test_postgres_reservations.py -v

Mandatory real local/CI PostgreSQL 16 isolated `rideguru_test`. Migration 004
backfill of actual started-state fixture, unchanged previous start/reservation
contract, completed driver starts another ride, PIN/hold history, wrong actor
or phase, idempotency, expired authorization still completes, concurrent
completion/capture, reused/mismatched/invalid-time capture, immutable balanced
journal, partial-write/rollback and current read. See PR actual outcomes; skips
are not passes. No actual sandbox payment provider, HTTP/device or live traffic
validation. Existing protected preview is unaffected.

Rollback: restore the isolated pre-005 backup or disposable schema; reverting
only application code against new statuses/active registry is not safe. Do not
migrate production. Keep dependent PR stacked until #172, #180 reviewed/merged;
retarget and verify ancestry + CI then. Subsequent #131/#132/#167/#177: real
service composition and Redis, verified provider test integration, capture/void
worker/reconciliation/ledger allocation and operational gates.
