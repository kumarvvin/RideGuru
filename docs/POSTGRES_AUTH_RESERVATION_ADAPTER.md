# P1b increment 1 — synthetic authenticated reservations

Proposal #131. Builds on the isolated #31 PostgreSQL reservation engine. This
does **not** switch the app from SQLite or expose HTTP authentication. Only a
trusted local synthetic fixture creates accounts linked to existing rider or
driver rows. Migration 002 adds normalized principals and a digest-only,
expiring single session per principal (rotation on login). Passwords use the
existing pilot scrypt helpers. No actual people, provider tokens or credentials.

`PostgresPilotAccounts` exposes synthetic login/logout and existing request,
offer, reserve, release, cancel and scoped rider history. It derives the actor
from the server's session-to-principal link. The reservation engine checks the
session, principal role, disabled flag and linked actor in the same DB
transaction **before receipt replay or state changes**. Principal then session
locks serialize rotation and disable against commands; a revoked/expired token
cannot return an old receipt. Existing booking locks, offer expiry, idempotency,
driver-window exclusion, audit and outbox remain unchanged. Successful holds
are still `RESERVED_TEST`, not confirmed rides.

## Evidence and rollback

Run the existing dedicated PostgreSQL 16 test suite from
[POSTGRES_RESERVATION_FOUNDATION.md](POSTGRES_RESERVATION_FOUNDATION.md).
The existing mandatory real-service CI job now tests forward migration from
001, stable existing records, login/role/ownership, rotation/logout/expiry,
cross-worker replay and concurrent accept plus P1a regressions. No live DB.
Migration 001 is unchanged; 002 is additive. Keep the existing SQLite app and
switch nothing; restoring or dropping a disposable test schema is the rollback
for this increment, not a production migration strategy.

Still pending: authenticated runtime/API wiring, PostGIS proximity, real
global login abuse limits and provider identity, normalized vehicle and fare
snapshots, complete trip/PIN/payment/ledger lifecycle, import parity, outbox
delivery, backups, actual load tests and independent security/release review.
This adapter is not a production identity provider or a production database.

