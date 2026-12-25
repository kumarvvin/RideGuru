# PostgreSQL driver businesses (#189)

Driver businesses (#113, #114, #116) on PostgreSQL. Code: `backend/postgres_driver_business.py`. Migration: `008_driver_business.sql`, after Codex's 006 (#199) and #190's 007, as agreed on #54.

It reuses Codex's `driver`, `rider`, `ride`, `invitation`, `offer` and `reservation`. There is no second ride table, and no fares or payments are added.

## Tables

| Table | What it holds |
|---|---|
| `driver_business` | The owner's settings, versioned: name, booking days ahead, notice, buffer, daily limit, `OWN_ONLY` or `FILL_GAPS`, workdays, and hours in Houston time. |
| `business_invite_code` | **Single-use** codes. Only a SHA-256 of the code is stored. The owner sees the code once; a retried request doesn't show it again. |
| `business_join_miss` | Failed join attempts, kept even though the join is refused. At most 10 an hour per rider. |
| `business_customer` | A rider linked to a driver: `ACTIVE`, `LEFT` or `REMOVED`, with consent time, the owner's note and a version. |
| `ride_driver_preference` | `ONLY` or `FIRST` for a ride. It references `ride(id)` and copies nothing. |
| `business_proposal` | A ride the owner enters. When the rider confirms it, `ride_id` points at the ordinary ride it became. |
| `business_command_receipt`, `business_event` | Idempotency, and append-only history. These are kept apart from Codex's ride receipts and events. |

## Rules

- **One rule for availability.** `business_conflict(driver, ride, start, end)` decides whether an owner can take a ride at a time. It checks working hours and workdays in Houston time, the buffer around held reservations and confirmed proposals, and the daily limit. The owner's commands call it, and so does a guard on new `HELD_TEST` reservations. Every caller locks the `driver_business` row first, so concurrent bookings are serialized: two proposals confirmed at once that would break the buffer give one `CONFIRMED` and one `UNAVAILABLE`.
- **ONLY** rides are never offered to another driver. Guards on `invitation` and `offer` enforce this.
- **FIRST** rides are offered to other drivers only after `first_until`. That is 5 minutes from the request, or the pickup if that comes sooner.
- **OWN_ONLY** owners get only their own customers' rides.
- **Setting a preference** works only on the rider's own `REQUESTED` ride, with one of their `ACTIVE` drivers, before anyone else was invited, and within that driver's booking days. `ONLY` also needs the driver's notice.
- **Proposals** can be made for an `ACTIVE` customer, 30 minutes to 7 days ahead. A proposal waits up to 2 hours (or until pickup).
  - **Who confirms:** only that rider can confirm it. Confirming makes the ride in the same transaction, using the same columns Codex's request command writes and its `REQUESTED` event, plus an `ONLY` preference.
  - **Races:** two confirmations, or a confirmation racing the owner's withdrawal, make at most one ride.
  - **Endings:** if the owner can't take it any more, the proposal becomes `UNAVAILABLE` with the reason. Past its wait, it expires.
- **Leaving or removal.** When a rider leaves, or the owner removes them, their waiting proposals are withdrawn. A removed rider can't rejoin, and the code just reads as unknown. A disabled account is refused.

## Guard errors (for #199 and #202)

Guards on Codex's tables put the reason in the message. The dispatch guards on invitation and offer (`PREFERRED_DRIVER`, `OWN_CUSTOMERS_ONLY`) raise Codex's candidate-local `RG001` (#199): `discover()` skips just that driver and Codex's commands report `DISPATCH_STALE`. The hold rules on reservation (`OUTSIDE_WORKING_HOURS`, `BUFFER`, `DAILY_LIMIT`) raise `RGB01`.

Codex's commands don't translate this code yet. Like the compliance hold (#191), it is the integration point raised on #54: one dispatch-eligibility predicate in 006, or a per-candidate savepoint in `discover()`.

## Privacy

Owners see riders as a rider reference (UUID) in their customer list, and as a booking reference (`RB-…`) in upcoming rides. A rider's proposal view doesn't include their own id.

Synthetic test schemas (`rg_test_*`) only. Not wired into a server until #202.

## Dispatch eligibility (#207, migration 011)

`011_business_dispatch_eligibility.sql` adds the ride-scoped rule that #208's discovery uses. It is additive; migrations 001–010 are unchanged.
- `ride_driver_dispatch_reason(ride, driver)` returns NULL when the driver may be invited. Otherwise it returns the reason: `PREFERRED_DRIVER` (ONLY, or an open FIRST window, for someone else), `OWN_CUSTOMERS_ONLY`, `COMPLIANCE_HOLD` (driver-wide, through #199's `driver_dispatch_blocked`), or the owner's `OUTSIDE_WORKING_HOURS`, `BUFFER` or `DAILY_LIMIT` for that ride's window.
- `ride_driver_dispatch_blocked(ride, driver)` is the boolean that #208 applies before it limits nearby and scheduled candidates, and checks again under the ride and driver locks before each invitation.
- The durable guards read the same rule. Invitation and offer (008's trigger, now on the shared rule) and a new hold-time recheck on `reservation` raise `RG001` with the reason. That recheck stops an offer made before the owner switched to OWN_ONLY from being held, and Codex's reserve reports `DISPATCH_STALE`. Hours, buffer and daily limit stay at hold time as `RGB01`, which the command reports as the reason itself (for example `BUFFER`).
- Lock order: ride, then driver, then `driver_business`. The advisory predicate takes no locks, so discovery can filter before it locks anything. The durable guards call `ride_driver_dispatch_reason_locked`, which takes the driver row and then `driver_business` FOR SHARE, so a settings change, hold or preference can't commit between the check and the write. `tests/test_pg_redis_business_locks.py` reproduces the scheduled-discovery-against-hold deadlock that an earlier lock in the predicate caused.
- A confirmed proposal creates its ride through Codex's canonical `PostgresReservations._create_ride`, which writes exactly one ride, one `REQUESTED` audit event and its outbox row. A replay with the same key returns the stored answer. Proposing or confirming while the driver has a driver-wide compliance hold returns `DRIVER_INELIGIBLE` and books nothing.
