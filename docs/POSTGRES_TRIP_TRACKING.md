# Assigned-driver live location (#249)

While a trip is assigned, arrived or in progress, its driver can share their device location with that
trip's passenger. Sharing is off by default and is turned on per trip.

## Rules

| | |
|---|---|
| Who writes | The driver of the ride's held reservation, after turning on "Share my live location with this passenger, for this trip only" |
| Who reads the position | Only that ride's passenger. The driver sees only that sharing works. Staff, other drivers and other passengers get `NOT_FOUND` or `FORBIDDEN` |
| When | `ASSIGNED_TEST`, `ARRIVED_TEST` and `IN_PROGRESS_TEST`. Before assignment the passenger sees "Live location starts once a driver is assigned" |
| A fix | From the browser's geolocation. Inside the service area, accuracy at most 200 m, taken at most 15 s before it arrives, and not more than 2 s in the future. At most one every 3 s per ride (the page sends one every 5 s) |
| Kept | Only the latest fix, in Redis, for 60 s. Never in PostgreSQL, logs, audit or any history |
| Freshness | "Live" up to 30 s, then "Location last updated N s ago", and gone at 60 s |
| End | Completing, cancelling or releasing the ride, or cancelling or releasing the assignment, deletes consent and fix. Every read and write also rechecks the ride, so a late fix or a missed delete returns nothing |

The server never makes up a position: no interpolation, snapping, prediction or default point. If
Redis is down, the passenger sees "Live location unavailable right now".

## Passenger status (automatic, every 4 s)

| Condition | Label |
|---|---|
| Before arrival, more than 300 m | Your driver is about X mi away (straight line). |
| Within 300 m | Your driver is nearby. |
| Within 75 m | Your driver is at your pickup. |
| Driver confirmed arrival | Your driver is at the pickup. |
| In progress | X mi to your drop-off (straight line). |
| Over 30 s old | Location last updated N s ago. |
| No consent | Your driver isn't sharing live location. |

Distances are straight-line to the ride's exact place. They are not road distance or an ETA, and there
is no traffic. Arrival and start stay driver-confirmed ride transitions; tracking never changes a ride.

Browser geolocation is allowed only on `/driver`, for the same origin (`Permissions-Policy:
geolocation=(self)`). Every other page keeps `geolocation=()`. Browsers allow geolocation only on HTTPS
or localhost. The optional Google Maps and Apple Maps links for the driver's next stop are unchanged.

## Actions (protected runtime)

| Action | Fields | Role |
|---|---|---|
| `share_location` | `ride_id, share` | driver |
| `post_location` | `ride_id, point {lat, lon}, accuracy_m, observed_at` | driver |
| `driver_location` | `ride_id` | passenger (position), driver (own sharing state) |

## Tests

Both run on real PostgreSQL 16, Redis 7 and Chromium. The coordinates are synthetic, on the fixture
streets.

- `tests/test_pg_redis_trip_tracking.py` covers:
  - trip-bound authorization and the refusal for staff
  - consent, the fix bounds and the labels
  - stale fixes and the 60 s expiry
  - trip end, cancel and release
  - a missed delete
  - no coordinate in any PostgreSQL table
  - Redis down, and no Redis call inside a database transaction
- `tests/e2e_pg_trip_tracking.py` runs at desktop and 390 px. The driver opts in, Playwright emulates
  the device location, and the passenger's labels change on their own. The test also covers:
  - arrival, the PIN start and completion
  - sharing ends on both pages and the location is deleted
  - no request leaves the origin
