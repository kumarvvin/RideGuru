# v0.11 — route-aware return advisory and offline optimization (draft)

Proposal #14, stacked on v0.10. Synthetic local pilot; no actual passengers,
driver verification, money, third-party API billing, public deployment or
production fare policy. AGPL-3.0-only. No upstream code copied.

## Functional evidence and intended use

- Drivers can compare going home empty versus an eligible full or partial
  return, based on actual road-model data if an operator supplies a local OSRM
  instance. Fixed zone centres only; no addresses or live traffic.
- The existing static IAH/Galveston corridor remains the explicit fallback when
  OSRM is unconfigured or unavailable. A valid matrix that marks a required
  route unreachable yields no departure advice, not an invented road.
- Directed matrix legs compute paid and remaining empty mileage, time and
  extra physical mileage. A speculative detour must be within 10 miles,
  20 minutes and 25% of both direct mileage and duration. These are test
  assumptions, not an approved policy. Already confirmed rides are not
  discarded for exceeding a financial/detour preference.
- Existing modeled constraints remain; complete route evidence is checked
  against the confirmed itinerary, including travel and repositioning. Worst
  disclosed pickup window, conservative ride duration and unload buffer are
  still required. The direct road duration is used for economic comparison
  but its arrival estimate cannot be earlier than the modeled minimum.
- The private cost/time comparison also shows the incremental target payout
  vs leaving empty, standalone time-and-vehicle cost and headroom. Inputs
  are the driver's chosen assumptions. These are estimates, not fare floors,
  discounts, platform-set prices or competitor information. No fare changes
  or assignments are made by the planner.
- Pilot authenticates and validates before fetching a cached bounded loopback
  matrix, then reauthenticates/reloads current booking state after I/O.
  Invalid routes, stale eligibility or cancellation cannot produce a stale
  recommendation. No actual identities, ride times, addresses or GPS sent.
  Optional H3 labels coarse zone centres at resolution 7. H3 is not road
  distance, not driver eligibility, and not yet a global matching index.
- Separate offline exact one-to-one benchmark in
  `scripts/return_assignment_benchmark.py` uses only fabricated opportunity
  edges already scored for incremental value. Optional OR-Tools CP-SAT, with a
  bounded exact Python solver as a no-dependency fallback. No direct live
  marketplace integration or assignment. Example: greedy $80 versus joint
  $145 incremental value across 2 fabricated drivers/2 requests. This
  illustrates contention, not measured or guaranteed earnings.

## Upstream code and design evaluation

| Repository / pinned source | Decision |
|---|---|
| [Uber H3 Python](https://github.com/uber/h3-py/blob/5fbbdefd53579f53684db3cb9576fb09337e0076/src/h3/api/basic_str/__init__.py) | Optional h3 v4 API for hierarchical zone labels; distance/travel eligibility remains based on road evidence. |
| [OSRM HTTP docs](https://github.com/Project-OSRM/osrm-backend/blob/c694f3e9cf8c389b7fe20fdc3740ca91aca91618/docs/http.md) | Local /table service, directed durations/distances, null leg handling, explicit fallback. |
| [OR-Tools CP-SAT assignment example](https://github.com/google/or-tools/blob/100f66e6242ab8bf8d32feb8f3bf086db66ae2b5/ortools/sat/samples/assignment_sat.py) | Optional exact one-to-one benchmark (not dispatch). Integer values; proof of optimality before reporting OR-Tools success. |
| [Fleetbase Passenger package](https://github.com/fleetbase/passenger-app/blob/45012eed1bcfa0a6bf90ac33dcc52a1b6d492731/package.json) | React Native 0.86.0, AGPL-3.0-or-later, Fleetbase SDK v2.1.1, maps, geolocation, keychain and notifications. Potential mobile reference, not a drop-in client. |
| [Fleetbase Navigator package](https://github.com/fleetbase/navigator-app/blob/063956d07476e664dfcbf78e20f1a67fa9820f2c/package.json) | React Native 0.86.3, AGPL-3.0-or-later, Fleetbase SDK v1.2.x, background location, maps/directions and SocketCluster. Requires integration and commercial-dependency review. |
| [Fleet-Ops](https://github.com/fleetbase/fleetops/blob/4bd1d85807f75ea1e9641f4ea07a2fe911d824e3/README.md) | Laravel/Ember extension, dispatch/vehicle/workflow concepts. Not a drop-in Python backend. |

Fleetbase is worth re-evaluating for mobile UX and API integration but do not
fork wholesale. Its two clients reference different SDK versions; Android
react-native-maps uses Google Maps service configuration, and the upstream
background-geolocation SDK requires licensing for release builds (check
the exact pinned dependency/version before use).
See [background location licensing](https://github.com/transistorsoft/react-native-background-geolocation#-licensing)
and [map setup](https://github.com/react-native-maps/react-native-maps/blob/master/docs/installation.md).
Prefer a MapLibre/native location proof-of-concept with minimum necessary,
consented updates; no proprietary SDK or API purchases. Keep Namma Yatri
as end-to-end benchmark, Colorado cooperative as later operations reference.
Cadence deferred: durable state/outbox already present; preserve local cost
and verify workload and failure cases before adding workflow infrastructure.

## Run

Use the [first ride guide](FIRST_RIDE_READY.md). Standard library only by
default, same pilot database schema and port 8082. Set
`AERO_PILOT_OSRM_PORT` to a separately running local OSRM server using a
lawfully obtained Houston-area extract. Route preview/table use only the
fixed illustrative centres. An actual OSRM process and map extract are
not bundled or verified.

Optional: `python -m pip install -r requirements-optimization.txt`.
No packages installed or payments incurred by default. Local package
index could not supply H3/OR-Tools in the development environment, so their
actual engine tests must be verified by the optional-dependency CI job.
The regular local tests exercise fallback and malformed data handling.
The separate fake OSRM HTTP service is not real street routing.

```powershell
python -m unittest discover -s tests -p "test_community*.py" -v
python scripts/pilot_return_route_smoke.py
python scripts/return_assignment_benchmark.py
```

No data migration; rollback to v0.10 with the same compatible synthetic
database, after backing it up. No auto booking, cross-driver exchange,
dynamic pricing or changes to confirmed commitments. Actual road/traffic
testing, flight feeds, real geocoding, mobile app/location testing,
driver-led offers and discounts, shared ride capacity, real payments,
operational and security review remain future gates.
