# Protected PostgreSQL return advisory (#236)

A read-only answer to the driver's question after a ride to IAH or HOU: wait for a ride back, or
leave empty? It adapts the driver's own PostgreSQL itinerary and live invitations to the existing
deterministic planner (`community_return.plan`, policy `community-return-v2`). When enabled, it
also runs the existing optional OR-Tools check. The planner and its economics are unchanged.

## Action
`POST /pg-preview/return_advisory`, with a driver session. Fields:

| Field | Meaning |
|---|---|
| `anchor_ride_id` | The driver's own ride that ends at the airport. |
| `destination` | Where the driver is heading, a catalog zone served from that airport. |
| `deadline_minutes` | 30–720. |
| `max_wait_minutes` | 0–180. |
| `cost_cents_per_mile` | 0–300. |
| `time_cents_per_hour` | 0–30000. |
| `min_value_cents` | The smallest gain worth suggesting. |
| `hypothetical_fare_cents` | The fare the driver would bid, 0 for none. |
| `at_airport` | The driver's own statement that they are still at the airport after completing the ride. Nothing tracks location. |

## Inputs (one REPEATABLE READ, READ ONLY snapshot)
- **Anchor.** The caller's own ride, with a confirmed vehicle, that ends at IAH or HOU. It is either held, or completed in the last 2 hours. A foreign or released ride reads `NOT_FOUND`.
- **Itinerary.** Every held ride of the driver, mapped to the planner's route model. A booked ride with no supported route or drop-off is never dropped: the result is `COMMITMENT_REVIEW` with no options.
- **Candidates.**
  - **Invitations:** live, versioned invitations to this driver from the anchor airport. They must not be expired or declined, the ride must still be REQUESTED, and they must fit the vehicle's seats.
  - **Fare used:** the driver's own pending bid (`OWN_OFFER_PENDING`), or else the entered fare (`HYPOTHETICAL_FARE`). With neither, the invitation is skipped as `no_fare`.
  - **Booked rides:** a booked ride back from the airport is `CONFIRMED`, and the planner keeps it (`KEEP_CONFIRMED`).
- **Compliance.**
  - Verification, vehicle readiness and `driver_dispatch_blocked` are checked first.
  - Any block gives `COMPLIANCE_REVIEW`, with no options.
- **Business rules,** if saved:
  - The day's remaining ride limit counts held and completed rides on that Houston date.
  - Elective candidates over the limit are skipped (`daily_limit`), as are those inside the buffer (`buffer`).
  - The rules also feed a trusted, server-derived OR-Tools policy. It never comes from the request.

## Output
- `decision`, `recommended` and `options`. Options are leave empty, full return or partial return, each with:
  - the coarse pickup hour, wait range and arrival time
  - the fare used and its certainty
  - modeled vehicle cost, net, and the gain against leaving empty
  - `ride_id`/`ride_version` for an invitation, or `booked_ride_id` for a booked ride
- `pricing.basis`: no return discount, surge or platform fee applies; costs use only the driver's rates.
- `skipped` (counts), `business`, `solver` (when `RIDEGURU_ORTOOLS_ADVISORY=1`) and the planner's `notice`.
- `bookable` is always false.

There is no rider identity, no other driver's data, and no exact pickup time for an unassigned
request.

**Solver.**
- `best_existing_option` checks the planner's choice with CP-SAT.
- Multi-ride sequencing needs a trusted policy and a local road matrix. This runtime has no road matrix, so the solver reports `TRUSTED_POLICY_REQUIRED` or `ROUTE_UNAVAILABLE` and never claims a route.
- Without OR-Tools the status is `DEPENDENCY_UNAVAILABLE`. The deterministic advice stays the same either way.

## What it never does
- It never writes to PostgreSQL or Redis, and never touches presence. The test compares a hash of every table and the Redis call count before and after.
- It makes no offer, booking, assignment, price or discount.
- The driver bids, if at all, through the unchanged offer path from the ride panel.

## Runtime facts the advice reflects
- **Dispatch invites only drivers with no held booking.** So return requests reach a driver who has completed the ride to the airport and is waiting there.
- **A driver still heading there sees "leave when ready" with no candidates.** That is not a planner limit.
- **One held booking per driver.** The runtime enforces this.

## Tests
- `test_pg_redis_return_advisory.py` (real PG16, Redis 7 and OR-Tools 9.14) covers:
  - full and partial returns, and off-corridor filtering
  - expired, declined and uninvited invitations
  - own-bid pricing, no fare, and an unreachable deadline
  - foreign and rider denial
  - the daily limit and buffer
  - a kept booking, an unmodelled booking, and a compliance hold
  - a stale or released anchor
  - the solver match and the forced dependency fallback
  - no writes
- `e2e_pg_return_advisory.py` (Chromium, desktop and 390px) runs after a real completed ride to IAH. It checks:
  - the presence prompt
  - the suggested full return and the partial and leave options
  - that no offer, booking or decline request is sent
  - that "Open request" only opens the ride panel, and both requests stay REQUESTED
