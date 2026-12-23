# Trusted multi-ride advice (synthetic pilot)

Proposal #149. This is a continuation of the optional OR-Tools adapter merged in
#154, not a replacement for the existing return-plan workflow. The backend
continues to decide actual availability, fare, identity, booking, checkout and
assignment; optimization never changes them.

## Runtime controls

* Default off. Set `RIDEGURU_ORTOOLS_ADVISORY=1` in the synthetic local process
  and install the existing optional OR-Tools requirements (9.14.6206 tested).
  The authenticated pilot's driver business switch must also be enabled for
  saving driver-specific business hours. No new HTTP input or route.
* The original recommendations and options remain unchanged. Only the existing
  additive `solver_advisory.multi_schedule` can include a non-bookable suggestion,
  based on the driver's own invitation IDs. Only a proven optimal multi-ride
  solution with at least two rides and positive improvement over the current
  recommendation and the configured incremental threshold is surfaced.
* A driver with a saved, versioned business policy, current approval and an
  availability window covering the entire planning horizon may qualify. Same
  Houston day, working hours, calendar blocks, current active vehicle, verified
  expiry through the deadline, reviewed class, actual passenger seats and
  occupied-seat baggage capacity are checked. Fixed rides cannot be dropped.
  Completed rides, including archived rides, reduce the daily ride count.
* The solver enforces the driver's extra buffer in addition to travel and
  turnaround, and uses the latest pickup plus travel duration to avoid overlaps
  while bounding waiting from the earliest possible prior completion. Existing
  confirmed estimated end times are respected. Hypothetical offers outside the
  fare cap or fixed-price booking rule cannot enter new multi-ride advice.
* All exact invited pickup times remain private: only coarse windows are used.
  No shared rides, special equipment, precise-point or stop routes, cross-airport
  optimization, uncertain fixed commitments, ambiguous day/hour, missing
  matrix, missing dependency, non-optimal timeout or unsupported policy is
  silently assumed feasible. Return to the original recommendation instead.
  Optional computation is bounded (32 tasks, 720 minutes, 0.2-second solver
  time; remaining cap clipped to 13); no network calls inside the solver.

## Reproduce

From the repository root, with the existing optional H3 and OR-Tools
requirements installed:

```sh
python -m unittest discover -s tests -p test_trusted_schedule_policy.py
python -m unittest discover -s tests -p test_schedule_optimizer.py
python scripts/benchmark_schedule_optimizer.py
```

The benchmark's independent exhaustive reference now evaluates worst-case
waiting against earliest prior completion. Results in a single local execution
using H3 4.3.1 and OR-Tools 9.14.6206:

| Synthetic measure | Result |
|---|---:|
| Schedule cases (10–13 offers each) | 100 |
| Exact independent reference matches | 100/100 |
| Solver fallbacks | 0 |
| Better than a single ride, generated cases | 100/100 |
| Solver p95 | 18.561 ms |
| H3 fixture drivers | 5,000 |
| H3 agreement with brute-force query | 100/100 |
| H3 index build | 99.923 ms |
| H3 query p95 | 1.916 ms |
| Linear query p95 | 3.834 ms |
| Combined one query + one solver p95 | 18.923 ms |

These timings are from a deliberately constructed benchmark, not real ride
searches, live OSRM traffic, database throughput, payment processing, fleet
dispatch throughput, or a production SLA. The H3 runtime selection retains a
residual full eligibility scan; benchmark H3 query speed is not an end-to-end
dispatch improvement. Synthetic generated cases favor multi-ride opportunities;
do not present them as predicted real driver earnings. The authenticated pilot
test supplies a synthetic local road matrix, reopens SQLite and checks that a
different rider cannot access the result and no bookings are changed.

## Known limits before production

The existing application uses a synthetic SQLite transaction and test
identity/authorization. A real production schedule needs indexed local-day
archive counts rather than this conservative 1,001-row bounded archive
lookup (more than 1,000 rows suppresses multi-ride advice). Live traffic and GPS
are not enabled, neither are real-time demand forecasting, airport staging
permissions, mobile displays for the multi-schedule field, or automatic
reassignment. Very conservative day, calendar, eligibility and route restrictions
deliberately suppress advice rather than fabricate a feasible schedule.
No booking, fare or payment changes, no schema migration and no new external
provider.
