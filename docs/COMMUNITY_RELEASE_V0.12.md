# v0.12 — rider and driver experience (draft, proposal #16)

Only authenticated, loopback synthetic pilot. No actual vehicle certification,
payments, deployment or service. No changes to legacy commission or live operations.

## Test workflow
1. Use the [first ride guide](FIRST_RIDE_READY.md). Review a synthetic driver
   application with one vehicle class, optional test child seats and wheelchair
   equipment; driver explicitly sets availability. Five classes: sedan, comfort,
   XL, SUV, premium. Occupied-seat luggage tables are illustrative, not inspection.
2. Passenger selects class, party, child seats, wheelchair-accessible requirement
   and up to two food/grocery/restroom stops (each 5–30 min). One wheelchair
   position reserves extra modeled seat and cargo capacity; only approved XL/SUV
   fixtures with wheelchair equipment qualify. No medical data. Real accessibility,
   restraint fit, service-animal duties, luggage dimensions and inspections remain
   independent operating gates.
3. Stops add 5 modeled miles and 10 travel minutes per stop plus selected dwell
   time. Example Katy–IAH 45 mi/60 min + 20-minute food and 10-minute grocery
   stops = 55 mi/110 min. Optional return road matrix includes those allowances;
   trip preview with stops deliberately uses modeled estimates, not direct-route
   geometry. No specific merchant, route waypoint, purchase or guaranteed timing.
   Driver independently includes requirements in their bid; fare locks on checkout.
4. After a completed ride, passenger may save/remove that driver. Driver may
   separately enable/disable directed invitations. Passenger chooses preferred-first
   (only the available, eligible preferred driver in round one; general pool on
   retry or if unavailable) or preferred-only. Both recheck current profile,
   availability, itinerary and revocation. Never disclose the rider identity or
   preferred driver ID in invitations. Favorites expose pseudonymous driver ID and
   opt-in only to their owner, not public contact details.
5. Exclusive search can explicitly widen while requested or awaiting replacement;
   old invitations/quotes close, and an already confirmed price remains locked.
   Preferred-first recovery searches other eligible drivers immediately. If no
   eligible driver is available, show support required, not a false reservation.
   Driver opt-out does not cancel an existing confirmed booking.
6. Repeat a completed itinerary with a new pickup. Copies class, party and stops,
   not old fare/assignment/preference/payment. The repeat makes a new request only.

## Implementation and verification
- Original AGPL-3.0-only implementation. Reviewed Namma Yatri's pinned
  [FavouriteDriver.hs](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/Backend/app/rider-platform/rider-app/Main/src/Domain/Action/UI/FavouriteDriver.hs)
  (authenticated rider-scoped favorites/list/remove; ours deliberately omits
  telephone numbers and uses completed-ride ownership and opt-in).
  Existing reference review links Confirm.hs (party/bag counts), allocation and
  cancellation flows. No upstream source copied.
- Authenticated endpoints GET/POST /favorites, GET/POST /preference-consent,
  POST /requests/{id}/repeat and /allow-fallback. Optional experience object
  on POST /requests: stops, child_seats, wheelchair_accessible,
  preferred_driver_id, preferred_policy. Reviewer approval of fixture remains
  mandatory. No extra persistent tables; additive fields in existing JSON
  payloads; old request shape preserved when extension defaults are used.
  Do not downgrade an active pilot DB; use a separate backup/test DB per branch.
- Run `python -m unittest discover -s tests -p "test_community*.py" -v`
  and `python scripts/pilot_first_ride_smoke.py` (HTTP first trip, equipment,
  stops, favorite/consent, repeat). No dependencies or hosting added.
- Scope, independent review, safety and operations sign-offs still required.
  Ordinary ratings, lost-and-found, support, verified accessibility, actual
  navigation, additional vehicle approvals and merchant ordering remain backlog.
