# Ratings and synthetic tips (#246)

A passenger who completed a ride can rate it once and add one **test** tip once. No money moves: a
tip is a balanced entry in a separate test journal, owed in full to the driver, with no fee, payout,
settlement or card.

## Rules

| | Rating | Tip |
|---|---|---|
| Who | The passenger who owns the completed ride | Same |
| When | Within 7 days of completion | Within 72 hours of the confirmed test capture |
| Needs | Ride and reservation `COMPLETED_TEST` | Also `CAPTURED_TEST`: no tip on an unconfirmed or failed capture |
| Values | 1–5 stars, up to 3 fixed tags (no free text) | No tip, $1–$50, or 10/15/20% of the fare (server-computed, half-up, capped at $50; under $1 refused) |
| Once | One per ride; immutable | One per ride (including "no tip"); immutable |

Every command carries an idempotency key. The same key with the same values returns the stored
result (`replayed: true`); the same key with other values is `IDEMPOTENCY_CONFLICT`; a new key after a
record exists is `ALREADY_RATED` / `ALREADY_TIPPED`. The ride row is locked `FOR UPDATE`, so concurrent
attempts serialize; the table keys catch any writer that skips the lock.

Migration `017_ratings_tips.sql` enforces the same rules in the database (guard triggers, error
`RG002`, for any writer that bypasses the service) and makes both tables immutable.

## Privacy

- The driver never sees a single ride's rating: only their own count and average, once they have 3
  ratings (`driver_rating`).
- Passengers see a driver's average on an offer only once the driver has 5 ratings, and never the
  driver's id.
- Staff see a ride's rating and tip in the ride detail (`ops_ride`).

## Ledger

`tip_journal_entry` posts each tip over $0: DEBIT `PROCESSOR_RECEIVABLE`, CREDIT
`DRIVER_TIPS_PAYABLE_TEST`. Fares, reservations, completions and `capture_journal` are unchanged, and the
fare reconciliation still agrees with `capture_journal_entry` alone. The finance summary adds a
separate `tips` block (total, tipped rides, balanced).

## Where it shows

- Passenger receipt: stars, tags, tip choices with a live total, "Test tip, no real payment", then the
  fare, tip and total.
- Driver statement: "Tips (test)" total, each item's tip, and their rating from 3 rated rides.
- Staff finance: "Tips (test)" tile and the balanced-tip-journal line; ride detail shows rating and tip.

## Actions (protected runtime)

| Action | Fields | Role |
|---|---|---|
| `rate_ride` | `key, ride_id, stars, tags` | passenger |
| `tip_ride` | `key, ride_id, choice (NONE, AMOUNT, PERCENT_10/15/20), amount_cents` | passenger |
| `driver_rating` | — | driver |

## Tests

Real PostgreSQL 16, Redis 7 and Chromium; every ride goes through the real booking, PIN start and
completion with the simulated capture.

- `tests/test_pg_redis_ratings_tips.py`: ownership, role and revoked-session refusals; stars, tags
  and tip bounds; the 7-day and 72-hour windows; idempotent replay and conflicting replay; one record
  per ride; database guards and immutability; concurrent tips with different keys (exactly one wins)
  and concurrent ratings with one key (one write); the balanced tip journal with fares and the capture
  journal untouched; statement, finance and staff detail; driver and offer thresholds; failed capture
  and canceled ride.
- `tests/e2e_pg_v1_acceptance.py`: the #245 journey now rates and tips on both layouts (15% on
  desktop, a typed $2.50 on a phone) and checks the receipt, driver statement, staff detail, finance
  tile and both journals, with every earlier assertion kept.
