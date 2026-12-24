<!-- SPDX-License-Identifier: AGPL-3.0-only -->
# PostgreSQL support cases and compliance holds (#191)

The #135 support and safety case queue and the #134 compliance actions run on PostgreSQL in
`backend/postgres_support_compliance.py`, with one migration. The SQLite demo and pilot keep `case_queue.py`,
`pilot_support.py` and `staff_team.py`, all unchanged. No HTTP route or UI uses the PostgreSQL version yet.

This change builds on #190 (staff sign-in and roles). The branch is stacked on #190's branch.

## Reused, not duplicated

| Need | Reused |
|---|---|
| Reporters (riders and drivers) and their sessions | Codex's `pilot_principal`, `pilot_session` and `_principal` (002) |
| Staff, capabilities and audit | #190's `staff_member`, its grants, `staff_audit` and `staff_command_receipt` |
| Rides, drivers and vehicles | Codex's `ride`, `driver` and `synthetic_vehicle`. Cases and holds reference them and copy nothing. |
| Categories, deadlines, templates, closures, reasons and redaction | `case_queue.py` (#135): one source for SQLite and PostgreSQL |

## Migration

The file is `008_support_compliance.sql` on this branch, after Codex's 006 (#199) and #190's 007. The agreed number is **009**; if #189 (008) merges first, this is renamed to 009 then.

**Dispatch (#199).** This migration replaces Codex's `driver_dispatch_blocked(driver, vehicle)` with the real rule. A NULL vehicle checks driver-wide holds; a vehicle checks driver-wide holds and holds on that car, so a held car doesn't stop dispatch with another eligible car. Placing a hold also revokes the driver's discovery epoch, under the driver lock, so a cached Redis entry is never authorized again and the driver must go online again after the hold is lifted. The hold guards on invitation, offer, reservation and assignment raise `RG001` (message `COMPLIANCE_HOLD`), Codex's candidate-local code: `discover()` skips just that driver, and Codex's commands report `DISPATCH_STALE`. `tests/test_pg_redis_compliance.py` runs Codex's own hold tests against these real holds.

| Table | Purpose |
|---|---|
| `support_case` | One row per report: the reporter, an optional ride, the category, priority, due time, owner, escalation, whether it's waiting on the reporter, the closure and a version. |
| `case_event` | Everything that happened, append-only. Each row is marked `STAFF` or `REPORTER`, and the reporter only ever sees `REPORTER` rows. |
| `case_owner_history` | Every owner of a case, with one open owner at a time. |
| `compliance_hold` and `compliance_hold_lift` | A hold on a driver, or on one of their vehicles, with a reason code, who placed it and an optional case. Lifting adds a row; neither table is ever edited. |
| `active_compliance_hold` (view) | Holds that haven't been lifted. |

How a case's state is set:
- **State column:** `support_case.state` is a stored generated column. It is RESOLVED, WAITING, ESCALATED,
  ASSIGNED or UNASSIGNED, taken from the facts in #135's order, so it can't drift from them.
- **Due time:** it is always the creation time plus 1, 24 or 72 hours by priority. A priority change keeps the
  creation time.

## Rules (#135)

- **Opening a case:** a rider or driver opens a case, optionally about their own ride. A rider can only name a
  ride they booked; a driver can only name a ride they held. Mismatch and lost-item reports need a ride.
  Emails and phone numbers are removed from what the reporter writes. The default priority is P1 for SOS and
  safety, P2 for mismatch, lost items and payment, and P3 for booking and service.
- **Who works which case:**
  - safety, SOS and mismatch need `cases.decide`;
  - other support needs `support.decide`;
  - escalated to safety needs `cases.decide`;
  - escalated to finance needs `finance.decide`.
  
  Anyone with `cases.read` sees the queue. A finance reviewer without it sees only cases escalated to finance.
- **Staff actions:**
  - **claim:** only when the case has no owner. Two staff claiming at once leaves one owner.
  - **note:** staff-only, redacted.
  - The owner only can: **release** (with a reason), **hand off** to an ACTIVE colleague who can work the case,
    **escalate** (support cases only, once; to safety with a priority bump or to finance; the owner is cleared
    for the specialist team), send a **message** from the templates (*Need details* puts the case in WAITING),
    change the **priority** (with a reason) and **resolve** it with a closure code. *SOS closed* is for SOS cases
    only.
- **Reporter actions:**
  - They can **reply** while the case is waiting.
  - **Support cases only**, because staff close safety and SOS cases: they can **withdraw** an open case, and
    **reopen** it once after a resolution and once after withdrawing it. The owner is kept on reopen.
- **What the reporter sees:** the case reference, a plain status, RideGuru's template messages, their own
  replies and the closure text. Never staff notes, staff ids or the owner.
- **Idempotency and versions:** every command takes an idempotency key and the case's expected version. A stale
  version is refused.

## Compliance holds

- **Placing:** staff with `drivers.verify` (Membership, the Lead) place any hold. Staff with `cases.decide` can
  place only a `SAFETY_REVIEW` hold. No case places a hold by itself.
- **The hold wins:** triggers on Codex's `invitation`, `offer`, `reservation` (new HELD_TEST holds) and
  `synthetic_assignment_snapshot` refuse a driver with an active hold, or the held vehicle. They raise
  `COMPLIANCE_HOLD`.
- **Races:** placing a hold locks the driver row `FOR UPDATE`, and the triggers lock it `FOR SHARE` before
  looking. An assignment racing a hold either commits first, so the hold is placed after it, or is refused. A
  test runs this race and checks the timestamps.
- **Existing work isn't undone:** a hold doesn't cancel a ride already assigned or underway. Staff handle that
  through the existing lifecycle, and nothing is cancelled automatically.
- **Lifting:** each lift is one row; lifting twice is refused. Placing and lifting are recorded in `staff_audit`.

## Tests (`tests/test_postgres_support_compliance.py`)

There is one boundary test, plus 8 that run against real PostgreSQL 16, with rides through Codex's commands and
staff through #190:
- opening a case: only about your own ride, redacted, idempotent, with the right priority and due time;
- the full support lifecycle, and what the reporter can and can't see; events are immutable;
- who sees and who works which case, including the finance-only view, and filters;
- escalation to safety (P1, one-hour due time), hand-off checks and owner history;
- two staff claiming at once;
- a driver hold blocks reserving and new invitations, then lifting it restores them; capabilities are checked,
  the audit is written and holds are immutable;
- a vehicle hold blocks only that vehicle; a safety review hold is linked to its case;
- a hold racing an assignment, three rounds.

```
RIDEGURU_TEST_PG_DSN=postgresql://rideguru_test@127.0.0.1:5432/rideguru_test RIDEGURU_REQUIRE_PG_TESTS=1 \
  python3 -m unittest tests.test_postgres_support_compliance tests.test_postgres_staff_access tests.test_postgres_reservations
```

## For Codex (#54)

The triggers change what Codex's tables accept. When a driver is on hold, Codex's commands raise PostgreSQL's
`RaiseException` with `COMPLIANCE_HOLD`, not a `ReservationError`. Mapping that to a domain code, for example
`DRIVER_INELIGIBLE`, and having #186 discovery skip held drivers, are Codex's to decide. The view
`active_compliance_hold` is there for that.

## Not in this change

- HTTP and console wiring.
- SOS alerts as their own records: the SQLite pilot keeps them in `pilot_safety`. Here SOS is a case category.
- Sharing lost-item contact details.
- Showing a driver that they're on hold. That needs a read on the #188 dashboard once both are merged.
