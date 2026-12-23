<!-- SPDX-License-Identifier: AGPL-3.0-only -->
# Book a ride for another adult (#133)

A rider can arrange a ride for another adult who has their own RideGuru rider account. The other person (the
**traveler**) sees the price and accepts or declines. **Nothing is sent to drivers and nothing is charged until
they accept.** When they accept, it becomes their own ride, booked through the usual booking path
(`itineraries.submit`), with every normal check.

Synthetic accounts only. Guests without an account, minors, and paying for someone else's ride are not in this
first scope (see "Not yet").

## Who can do what

| | Booker | Traveler |
|---|---|---|
| Propose (pickup, drop-off, time, class, seats, bags, comfort, note for the driver) | yes | – |
| Sees the price before deciding | yes, when proposing | yes, the same price |
| Accept or decline | – | yes |
| Withdraw while it is pending | yes | – |
| Chooses Personal or Business, and how to pay | – | yes, when accepting |
| Pays | – | yes (this scope) |
| Pickup PIN, live trip, map, contact with the driver, SOS, trip sharing | never | yes |
| Change the drop-off, reschedule, cancel | never: ask the traveler | yes, with the ride's own actions |
| Trip updates | only if the traveler agrees: status, pickup time, the driver's first name, car colour, make and model; after the trip, the final status and total | – |
| Stop sharing updates | – | any time |

The booker never sees the PIN, the live location, the plate, messages, phone numbers, the ride ID or the trip
points. The driver sees an ordinary ride for the traveler: the booker's account is not in any ride view
(`booked_by` is dropped from `_request_view`; only the traveler's own list shows "Arranged by …").

## States

```
PENDING ──accept──▶ ACCEPTED   (the ride exists, as the traveler's)
   ├──decline────▶ DECLINED
   ├──withdraw───▶ REVOKED     (booker)
   └──time / account deleted ─▶ EXPIRED
```

## Rules and exceptions

| Rule | Response |
|---|---|
| The traveler must be another active rider account (found by username in the pilot, by demo identity in the demo) | 404 "No rider account with that name…" |
| Booking yourself | 409: book your own ride as usual |
| A pickup less than 60 minutes away | 409: too soon, the traveler books it themselves |
| A proposal expires 24 hours after it is made, or 60 minutes before pickup, whichever is first | status EXPIRED; answering is 409 |
| At most 10 pending proposals per booker | 409 |
| A chosen driver, a business profile, a flight or how to pay in the proposal | 400: those are the traveler's choices |
| The most the ride could cost has gone up since it was shown | 409 on accept: the booker sends a fresh proposal. Consent always covers the price shown |
| `expected_version` does not match | 409 "This booking changed; refresh" |
| Same `request_id`, same body | the same answer (idempotent; accepting twice gives the same ride) |
| Same `request_id`, different body | 409 |
| The booker tries to withdraw after acceptance | 409: it's the traveler's ride now |
| Either account is deleted while the proposal is pending | EXPIRED |
| Someone other than the booker or traveler | 404 (no existence leak) |

Every write is a single transaction under the store's lock: a refusal (`Problem`) rolls back everything,
including the ride created by `itineraries.submit` on accept.

## API

| Method | Path | Who | Body |
|---|---|---|---|
| GET | `/guest-bookings` | rider | – returns `{sent, received}` |
| POST | `/guest-bookings` | booker | `request_id, traveler, itinerary{origin, destination, pickup_at, return_at, vehicle, seats, bags[, experience, price_mode, comfort, pickup_note]}` |
| POST | `/guest-bookings/{id}/answer` | traveler | `request_id, expected_version, accept[, share_updates, trip_profile, pay_with]` |
| POST | `/guest-bookings/{id}/revoke` | booker | `request_id, expected_version` |
| POST | `/guest-bookings/{id}/sharing` | traveler | `request_id, expected_version, share_updates` |

The typed contract is `GuestBooking` / `GuestBookings` in `docs/api/app-openapi.json`. The phone types come from the
same contract.

## Data model (for PostgreSQL, #131)

SQLite keeps this in the `_guest_bookings` bucket, like the other buckets, until #131 is approved. The relational shape:

```sql
CREATE TABLE guest_booking (
  id              uuid PRIMARY KEY,
  booker_id       text NOT NULL REFERENCES account(id),
  traveler_id     text NOT NULL REFERENCES account(id),
  itinerary       jsonb NOT NULL,                 -- as proposed; immutable
  price_shown     jsonb NOT NULL,                 -- the quote snapshot the traveler consented to; immutable
  status          text NOT NULL CHECK (status IN ('PENDING','ACCEPTED','DECLINED','REVOKED','EXPIRED')),
  share_updates   boolean NOT NULL DEFAULT false,
  consent_version integer NOT NULL DEFAULT 1,     -- bumps each time sharing changes
  created_at      timestamptz NOT NULL,
  expires_at      timestamptz NOT NULL,
  decided_at      timestamptz,
  itinerary_id    uuid REFERENCES itinerary(id),  -- set on ACCEPTED
  version         integer NOT NULL,
  CHECK (booker_id <> traveler_id),
  CHECK ((status = 'ACCEPTED') = (itinerary_id IS NOT NULL))
);
CREATE INDEX guest_booking_booker   ON guest_booking (booker_id, status);
CREATE INDEX guest_booking_traveler ON guest_booking (traveler_id, status);
-- ride.booked_by / ride.guest_booking_id: nullable columns on the ride, never exposed to the driver.
```

## Not yet (follow-ups)

- Guests without an account (by phone or email): needs a verified invitation, which is identity (Codex's lane, #54).
- The booker paying: needs a payment method that is not the traveler's, which is payments (#54).
- Minors: needs a guardian policy and is out of scope.
- Notifications: the traveler sees the proposal in Trips; push or SMS needs a provider and is not activated.
