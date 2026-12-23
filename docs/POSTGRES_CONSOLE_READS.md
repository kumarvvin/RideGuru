<!-- SPDX-License-Identifier: AGPL-3.0-only -->
# PostgreSQL read models: driver dashboard and admin operations (#188)

This is the first step in moving the driver and admin console from SQLite to normalized PostgreSQL.
`backend/postgres_console_reads.py` reads only what Codex's migrations already hold. It adds **no tables, no
migration and no writes**, and no HTTP route or UI uses it yet. The SQLite demo and pilot servers are unchanged,
and they remain what runs.

## Reused, not duplicated

| Need | Reused from |
|---|---|
| Connections, timeouts, schema guard (`rg_test_*` only) | `PostgresReservations.transaction` (#131) |
| Riders, drivers, vehicles, rides, invitations, offers, reservations, assignments, audit | migrations 001–003 (#131, #171) |
| Driver sessions | `pilot_principal` and `pilot_session` (002); token digest from `pilot_accounts.token_digest` |
| Test fixtures | Codex's request, offer, reserve, assign, arrive, release and cancel commands |

The session check repeats the conditions of Codex's `_principal` without its `FOR SHARE` locks, because
PostgreSQL forbids row locks in a read-only transaction. A session revoked after a read has started is refused
on the next call.

## Every call is one snapshot

Each method runs a single `REPEATABLE READ`, `READ ONLY` transaction. As a result:
- one page is consistent, even while drivers and riders are committing;
- a write fails in the database (`25006`), and a test checks this;
- a database that's down or timing out returns `UNAVAILABLE`, never a partial answer.

## Driver dashboard

`driver_dashboard(token, closed_limit=10, closed_before=None)` is for the `driver` role only. A passenger gets
`FORBIDDEN`. A bad, expired or disabled session gets `UNAUTHENTICATED`.

| Part | What it holds |
|---|---|
| `profile` | Eligibility, the verification date (and whether it has expired), the availability window and seats. |
| `vehicles` | Seats, readiness, the verification date, and flags for expired or expiring within 7 days. |
| `invitations` | Open invitations: unexpired, the ride still REQUESTED at the invited version, the pickup not yet started, and no offer sent yet. |
| `offers` | Pending offers: unexpired and still on the ride's current version. |
| `schedule` | The driver's HELD_TEST reservations, with the ride phase (RESERVED, ASSIGNED, ARRIVED and later phases) and the assigned vehicle. |
| `closed` | Released and canceled holds, newest first, keyset-paged with `closed_next`. |
| `counts` | The number of items in each part, plus the total of closed holds. |

A driver sees only their own rows. Rides are shown by booking reference (`RB-…`). The rider's id and account,
password hashes, salts and session digests are never returned, and a test checks the JSON.

## Admin operations

These take a capability set from the trusted caller. PostgreSQL staff sign-in (#190) will replace that with a
session. The repository checks the capability itself.

| Method | Needs | Returns |
|---|---|---|
| `ops_overview(caps)` | rides.read | Rides by phase, open invitations, active holds, drivers (eligible now), riders, and attention counts. |
| `ops_rides(caps, filters, limit, before)` | rides.read | Filters: `status`, `driver`, `rider`, `window_from`, `window_to`. Newest first, keyset-paged, with a total and per-ride flags. |
| `ops_ride(caps, ride_id)` | rides.read | Holds, offer and invitation counts, assignment snapshots and the audit timeline (up to 200 events, marked if truncated). |
| `ops_attention(caps, limit)` | rides.read | Items that need someone (below). |
| `ops_drivers(caps, filters, limit, after)` | people.read | Eligibility, vehicles (ready, expiring), active holds and account state. Filter: `eligible`. |
| `ops_riders(caps, filters, limit, after)` | people.read | Ride counts (open, canceled) and account state. |

Each attention item names what needs someone:

| Kind | Raised when |
|---|---|
| REQUESTED_PAST_START | A ride is still REQUESTED after its pickup window opened. |
| HOLD_PAST_END | A HELD_TEST reservation is still open after the window ended. |
| VERIFICATION_EXPIRED | A driver is marked eligible but their verification has passed. |
| VEHICLE_EXPIRED / VEHICLE_EXPIRING | A vehicle's verification has passed, or passes within 7 days. |

Validation rules:
- An unknown filter, a phase the schema doesn't allow, a malformed time, a bad id or cursor, or a limit over 100
  is refused rather than ignored.
- The allowed phases are read from the ride table's CHECK constraint, so Codex's later phases (004 onward) can
  be filtered without a code change.

## Tests (`tests/test_postgres_console_reads.py`)

They run against real PostgreSQL 16, with every ride taken through Codex's commands:
- the dashboard follows each command;
- stale, expired and released rows drop out of the right lists;
- history pages have no duplicates or gaps;
- access is checked, and no secrets are returned;
- reads change no count or version;
- the snapshot is `repeatable read` and read-only, and writes fail;
- a database that's down gives `UNAVAILABLE`;
- the capability matrix holds;
- ride search filters and paging work, and the detail timeline is in order;
- each attention flag appears only once it is due;
- the driver and rider lists page and filter correctly.

The tests run only when `RIDEGURU_TEST_PG_DSN` points at the local `rideguru_test` database. Otherwise they are
skipped, and with `RIDEGURU_REQUIRE_PG_TESTS=1` they fail.

```
RIDEGURU_TEST_PG_DSN=postgresql://rideguru_test@127.0.0.1:5432/rideguru_test RIDEGURU_REQUIRE_PG_TESTS=1 \
  python3 -m unittest tests.test_postgres_console_reads tests.test_postgres_reservations
```

**CI:** the `postgres-reservation-integration` job runs only `test_postgres_reservations.py`. A change to
`test_postgres_*.py` has been requested on #54; assistants don't edit `.github/`.

## Railway

This prepares the reads that the console will use with Railway Postgres. It doesn't connect to it:
- the schema guard still allows only `rg_test_*` schemas;
- no Railway database, Redis or credentials are touched;
- switching the runtime over is a separate decision under #177.

## Rollback

Delete the three new files. Nothing else depends on them.
