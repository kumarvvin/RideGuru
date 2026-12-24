# PostgreSQL pickup and start (#179)

This is an isolated database increment, stacked on #172's exact assignment
foundation (`a432459ed1da32483c40efe581b26de44dbb8fd4`). No production
schema, provider integration, HTTP entrypoint, charge, Railway or real rider
operation. The durable methods are intended to become common domain commands,
not a simulation of transactional correctness. Existing SQLite remains separate.

## Storage and transaction boundary

Migration 004 retains prior reservations and vehicle snapshots. Adds an
immutable start record referencing the held reservation, accepted fare/offer,
PIN and payment authorization. `IN_PROGRESS_TEST` keeps the scheduling hold;
no completion, capture or payout exists. One start per ride/reservation and a
unique driver start protect against duplicate or simultaneous active starts.
Until a later completion migration, a started driver cannot start another
ride, even after the scheduled end. Overtime/recovery and completion must be
implemented before runtime use; no claim that future reservations account for
an actual overdue ride. Legacy pre-start close commands reject underway rides;
a DB trigger also rejects closing an already-started hold.

`TestPaymentEvidenceStore.record` is a server-only persistence boundary for
**already verified** sandbox/test authorization evidence. It does not verify a
provider, synthesize a payment outcome or accept a client success flag. The
composition root must verify signed events, merchant/account realm, provider
state, actual authorization expiry and unique mapped reference outside a DB
transaction, before invoking this adapter. The UUID reference is an opaque
internal mapping (not a live provider identifier). Exact reservation, fare in
integer USD cents, authorization reference and expiry covering the ride's
window are required. Duplicate identical evidence before start is idempotent;
reference reuse or changed evidence fails. Payment authorization revocation,
void/capture/refund webhooks, provider failures after start, settlement/ledger
and reauthorization need separate integrations. A closing pre-start hold
atomically marks its authorization VOID_REQUIRED and revokes the PIN; this is
an obligation to reverse the payment hold, **not a successful provider void**.
No network work inside the transaction. The internal payment audit event uses
a distinct reserved service actor ID rather than falsely attributing it to the
rider. The existing release/cancel outbox event and durable obligation are
available to a future worker; no external worker currently exists.

The owning authenticated passenger may issue one short-lived six-digit PIN
per arrived hold, beginning within two minutes of pickup and before the window
ends. An externally supplied stable, random 32+ byte server key derives the
PIN using domain-separated HMAC, and stores only a keyed verifier. Use an
isolated secret manager and stable key across authorized replicas/restarts;
key rotation while a PIN is pending is not implemented. A repeated issue with
the same key reproduces the original response PIN without raw PIN storage; an
old receipt may return an expired/revoked/consumed code, which cannot start the
ride. No reissue/reset after expiry or five bad attempts for that hold. Test
recovery requires cancellation/reassignment; production verification and
secure recovery/abuse policies remain gates. Both the pre-start window and
PIN lifetime (up to 10 minutes, capped by scheduled end) are database-clock
bounded. No raw PIN in command payload fingerprint, response receipt, audit,
or outbox. The owner must receive it through a future secure non-logging API;
never log or expose the returned PIN to other riders/drivers.

Start takes the current assigned driver's authenticated session and exact ride
version. Recheck assignment/phase, pickup window, eligibility, assigned car,
held fare, matching valid payment evidence and PIN under the same transaction.
Wrong well-formed guesses commit a bounded counter and redacted receipt,
replaying the same key does not count twice. Correct PIN consumes the gate,
records start, increments ride version and inserts audit/outbox and command
receipt atomically. No same-key different-payload replay, no PIN reset by
starting again, and concurrent starts or pre-start cancellation cannot both
succeed. Session authorization rechecked before replay. Keep the server-side
key stable; no trust in client actor, payment state, cache or GPS source.

## Evidence and integration dependencies

Mandatory real PostgreSQL 16 integration suite (isolated `rideguru_test`):

    RIDEGURU_REQUIRE_PG_TESTS=1 RIDEGURU_TEST_PG_DSN=... python -m unittest discover -s tests -p test_postgres_reservations.py -v

Tests extend #172's unchanged assignment behavior and migration upgrade
001/002/003→004. Exercise exact actor/phase/version, missing/mismatched/expired
payment authorization, PIN expiry and durable attempts, revoked hold,
provider-reference replay, start replay/restart, atomic outbox rollback and
concurrent start/cancel. See PR evidence for actual outcomes. Real PostgreSQL
transactions on fictional test records, not a verified sandbox provider or
production lifecycle demonstration. Unimplemented gates after review: actual
provider verification/revocation and ledger/capture/refund/void, authoritative
completion and driver schedule recovery, HTTP/service composition using
#177 mode contract, Redis availability/runtime integration (#167/#174).

Rollback: restore the pre-migration isolated snapshot or recreate disposable
test schema; reverting code alone cannot write new ride statuses safely.
Forward migrations are checksum-tracked. Do not migrate a live database or
modify existing parent branches. Child draft remains dependent on #172; retarget
and rerun after parent review/merge. No deployment or additional cost.
