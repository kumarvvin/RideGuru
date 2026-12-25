# Protected PostgreSQL vehicle registrations (#234)

The internal garage service lets an authenticated synthetic driver submit and
read their own pending vehicle registrations. It uses the existing pilot
session and the driver linked to that session. The service accepts fixture
make and model, a `TEST`-prefixed plate, and one to six passenger seats.
There is no document upload or vehicle provider call.

`submit_registration` takes a driver session and a UUID request key. The same
key and normalized details return the same registration ID. Reusing a key
with changed details is refused. A normalized fixture plate can occur once
per test schema. PostgreSQL enforces uniqueness and stores the immutable
submission with its owner and time. `list_registrations` returns the owner's
latest submissions and reports whether the requested page was truncated.

A registration ID identifies a pending submission. It has no row in
`synthetic_vehicle` or authority to accept an offer, select a car or start an
assignment. Existing verified vehicles, bookings and snapshots keep their
current behavior until a staff decision (below).

Migration 014 is additive and validated after the pinned 012 and 013
candidates. Align to the exact integrated main commit after those migrations
land. Validation uses a disposable loopback PostgreSQL database and the
mandatory `test_postgres_vehicle_garage.py` selector.

## Garage, renewal and review (migration 015)

All of this is synthetic test evidence. Nothing is uploaded, no document is
checked and no vehicle provider is called.

**Driver actions** (driver session, `POST /pg-preview/<action>`):

| Action | Fields | Result |
|---|---|---|
| `garage` | none | The driver's own vehicles and registrations. Each vehicle shows `ready`, `verified_until`, `verification_expired`, `expiring_soon` (14 days), `on_hold` (canonical `driver_dispatch_blocked`), `dispatchable`, display details if known, and the latest renewal with its decision. |
| `add_vehicle` | `key`, `make`, `model`, `plate`, `seats` | Codex's `submit_registration`, status `PENDING_REVIEW`. |
| `renew_vehicle` | `key`, `vehicle_id` | A pending renewal with the next `evidence_version`. A foreign vehicle reads `NOT_FOUND`. A second request while one is pending is refused with `RENEWAL_PENDING`. |

A pending registration or renewal changes nothing. The vehicle keeps its
validity until a decision or its original expiry.

**Staff actions** (staff mode, capability `drivers.verify`; among the staff
test accounts only `staff_lead` has it):

| Action | Fields | Result |
|---|---|---|
| `vehicle_reviews` | `limit` | Undecided registrations, plus the latest undecided renewal per vehicle, oldest first. |
| `review_vehicle` | `key`, `kind` (`REGISTRATION`/`RENEWAL`), `subject_id`, `evidence_version`, `decision` (`APPROVED`/`REJECTED`), `reason` (3–280 characters) | One decision per submission. |

Decision rules:

- **Exactly one decision per submission.** A second decision is refused with
  `ALREADY_DECIDED`. Two concurrent reviews decide once; this is tested.
- **Stale evidence is refused.** A decision on an older renewal version is
  refused with `STALE_EVIDENCE`.
- **Retries are safe.** The same key replays the stored decision. Reusing a
  key with different fields is refused with `IDEMPOTENCY_MISMATCH`.
- **Every decision is audited.** It is written to `staff_audit` as
  `staff.vehicle_review`, with before/after validity and the reason.
- **Approving a registration** creates the real `synthetic_vehicle` (ready,
  verified for 365 days) and its immutable `fixture_vehicle_profile` (make,
  model, plate).
- **Approving a renewal** extends `verified_until` to the later of now and
  the current expiry, plus 365 days.
- **Rejection changes no vehicle.** The driver sees the reason.
- **A decision does not affect compliance holds.** A held vehicle stays
  blocked after its verification is renewed.

Every other staff view stays read-only. `staff_session.read_only` is false only
for roles with `drivers.verify`.

**Booked history.** When an assignment snapshot is written, a trigger copies the
vehicle's approved make, model and plate into the immutable
`fixture_assignment_vehicle_label`, in the same transaction. `passenger_ride`,
`driver_ride` and `assignment` return `assigned_vehicle` with `seats`,
`details_available` and the captured label. Later garage changes never rewrite
it. Vehicles that predate the garage, and older rows, read as details
unavailable.

**Selecting a vehicle** is unchanged: the driver picks a verified, ready,
non-held vehicle when confirming the assignment (`assign`). That is before the
ride starts, and the canonical assignment rules still apply.

**Tests:**

- `test_postgres_vehicle_garage.py` (real PostgreSQL): review, rejection,
  renewal of an expired vehicle, stale and concurrent decisions, the
  compliance-hold separation, foreign denial, and the immutable booked label.
- `e2e_pg_vehicle_garage.py` (Chromium, PG16 and Redis 7): the driver adds a
  vehicle (desktop); the lead approves it at 390px; the driver renews at 390px;
  the reviewer rejects the renewal; the passenger sees the booked-vehicle label;
  and auditor, operations, driver and rider review attempts are refused.
