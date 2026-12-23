# Synthetic PostgreSQL assignment and arrival (#171)

This is a test-only increment on the P1a/P1b PostgreSQL reservation foundation.
It is not a runtime storage cutover, full ride lifecycle, or authorization to
transport or charge a passenger. The SQLite pilot remains unchanged.

## Transaction and schema

Migration 003 adds a vehicle registry (trusted fixture ownership, readiness,
seat capacity and validity), an immutable snapshot referencing the original
reservation, driver, offer and fare (integer cents), and versioned phases:

- REQUESTED -> RESERVED_TEST (existing authenticated rider acceptance).
- RESERVED_TEST -> ASSIGNED_TEST (linked driver chooses eligible owned vehicle).
- ASSIGNED_TEST -> ARRIVED_TEST (linked driver, current readiness rechecked).
- ASSIGNED_TEST/ARRIVED_TEST -> REQUESTED (driver release, hold closed).
- ASSIGNED_TEST/ARRIVED_TEST -> CANCELED (rider cancellation, hold closed).

The existing reservation stays HELD_TEST until release/cancel, so the same
partial unique index and temporal exclusion continue preventing double bookings.
Snapshots survive closure and cannot be modified or deleted with ordinary DML.
Legacy release/cancel commands reject the new phases rather than bypassing
the version guard: call the dedicated lifecycle operations. No START or
complete method exists; durable verified PIN and test payment authorization
must precede those transitions in a later independently reviewed increment.

All writes use the existing command receipts, actor-bound session checks
before replay, ride locks/version checks, audit and outbox transaction. A
vehicle is checked under the row lock, against the authoritative hold owner,
seats and validity. A current vehicle readiness change does not rewrite the
historical snapshot; arrival fails closed until a current eligible vehicle
record exists. Assignment read is limited to the currently held ride's driver
or owning passenger; historical assignment read access is future work.
Separate drivers cannot edit each other's vehicles via this facade (vehicle
fixture setup is a trusted SQL test harness; no public management API).

No Redis operation is performed within PG transactions. Redis candidates
remain advisory, never a source of ride status or assignment authority.

## Verification and rollback

Run the mandatory existing PostgreSQL16 CI suite in an isolated test schema:
`RIDEGURU_REQUIRE_PG_TESTS=1 RIDEGURU_TEST_PG_DSN=... python -m unittest discover -s tests -p test_postgres_reservations.py -v`.
The test DSN must be the local synthetic rideguru_test database. Added coverage:
002 -> 003 upgrade retaining active hold, ownership and readiness, immutable
snapshot, stale and replay guards, competing assignment workers, release and
cancel races, transaction rollback on outbox failure, login revocation.
No real credentials, vehicles, locations or payments. Do not migrate a live DB.

Forward-only migration with checksum; restore the pre-migration synthetic
snapshot or recreate the disposable schema to roll back. A code rollback
alone must not use an older adapter to write newer phases. No production data
migration, pooling, load qualification, PostGIS, API wiring or payment/PIN
parity is claimed.
