# v0.16 — Driver-controlled return watch and accountable impact

Proposal #26 on v0.15. Local synthetic authenticated pilot, airport-first. Neither cloud deployment nor live financial transactions are authorized.

## Workflow
1. Driver with eligible airport outbound anchor selects home destination, deadline, wait tolerance, own vehicle cost/time value, minimum incremental value, and their own chosen driver fare.
2. Save one private watch per driver, separate from the existing read-only advisory. Observe only eligible actual synthetic requests through existing scoped invitations. No demand prediction, passenger contact or pre-reservation.
3. For a full or explicitly modeled partial return meeting the entire disclosed hour window, deadhead comparison and conservative itinerary, send a deduplicated private in-app notice. Matching uses the cheaper fixed model, even when optional OSRM preview is enabled. No network I/O in scheduler. State is WATCHING, SUSPENDED, EXPIRED, or STOPPED.
4. Driver explicitly submits the chosen fare; passenger sees normal itemized pricing and the driver-chosen return label. No invented reference/list price, promised discount, subsidy, price coordination, competitor bids or automatic assignment. Revalidate the same watch version, invitation, economics and all commitments when quoting/checkout.
5. Revocation, replacement of watch, loss of eligibility/availability, stale anchor, changed schedule/flight/safety hold, invitation expiry or infeasible route retires an unaccepted return quote. Confirmed rides, authorization, locked fare and recovery rights remain unaffected. Watching after a completed drop-off requires a renewed airport-presence declaration and recent completion; never assume GPS presence.
6. Reviewer-only scorecard counts actually completed **synthetic** matched same-driver chronological pairs. Offer-time modeled empty miles converted, physical miles delta, incremental net and time-adjusted incremental value count only once per outbound. Failed, cancelled, reassigned or incomplete cycles are not credited. This is attribution, not proof of actual avoided miles, net profit or causal impact. The outbound and return can still be completed independently if paired circumstances later change.

## Worked example: Houston test corridor

Assumptions: IAH–Katy 45 modeled miles, 60 minutes; driver independently chose $55 return fare, $0.45/mi vehicle cost and $10/hour time value. The outbound/return fit with the 20-minute handoff and a disclosed pickup hour; worst-case wait is 100 minutes. Same road miles on empty or paid return. Vehicle cost $20.25 in both cases. Return net before time cost goes from -$20.25 to $34.75 (a $55 improvement). Extra waiting/unloading 120 min costs $20 on this driver's own assumptions, leaving $35 modeled incremental value. Converted empty miles: 45; actual physical miles avoided: zero on this driver's route. System cost and passenger baseline price are not established by this example.

Partial example: IAH–League City during a Galveston return, modeled total 71 mi, 49 paid and 22 empty, zero added physical miles in the corridor model. The interest watch does not suggest a route not present in the model. Real road geometry, traffic, occupancy and terminal access can change all results.

## Implementation
- `backend/pilot_return_watch.py` extends existing conservative route advisory, eligibility, invitations, bid/checkout and SQLite event transaction.
- GET/POST `/return-watch` (driver only; POST version/idempotency, enabled and plan/null); POST `/invitations/{id}/return-offer` (driver scoped version/idempotency), GET `/return-impact` (reviewer only). Existing authorized passenger offer route adds only `offer_kind`; no private anchor, cost assumptions or competing bids.
- Reminder uses same private inbox and expiry. Pilot schema 6 adds watch bucket and optional internal quote attribution. Migration v3/v4/v5 → v6, mode validated; demo remains v3. Rollback restore pre-upgrade snapshot + older build; do not downgrade header.
- No new runtime dependency or service. Existing capacity and SQLite serial writer limitations still apply. Local watch is bounded; it does not yet create additional invitations beyond the existing fair dispatcher, guarantee backup, pool riders, predict actual passenger bookings or guarantee a discount.
- Namma Yatri reference: reviewed pinned allocator `DriverPoolUnified.hs` (candidate scope, driver go-home tags); compare [mobility reference register](MOBILITY_REFERENCE_REVIEW.md). Differentiator and implementation are original; no upstream code copied.

## Tests and release gates
Unit tests cover full/partial route, unprofitable/unmatched candidate, offer/checkout, permissions, replay, expiry, watch restart, flight hold, stop/revoke, retained authorization, paired attribution and migration. HTTP smoke adds actual synthetic watch and checkout (mock OSRM remains isolated); browser checks opt-in and stop controls. See [productization gate](PRODUCTIZATION_GATE.md). Independent review required; no production safety/financial assurance or operational permission.
