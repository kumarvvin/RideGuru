# v0.15 — Flight-aware continuity and private notifications

Proposal #24, based on v0.14. RideGuru supports an airport-transfer pilot with an internal return-trip optimizer. The authenticated loopback pilot accepts only synthetic flight references, never real booking locators, passenger names or tickets. No actual airline feed, push/SMS, travel assurance or public operation.

## Flight scenarios and decisions

| Scenario | Behavior |
|---|---|
| Optional linked flight | Passenger attaches a TEST-number, schedule with timezone and terminal buffer (inbound 15–180 min, outbound 90–240 min; pilot bounds). Private plan belongs to a specific ride, airport, direction and unique link generation. Unlink explicitly confirms manual coordination. |
| Flight arrives 45 min late | Reviewer posts a normalized flight observation; estimated arrival plus buffer gives a proposed later pickup. Only the passenger can apply it. The existing driver must acknowledge the changed schedule or release/recovery must occur; the fare and payment authorization stay locked. |
| Back-to-back conflict | Candidate itinerary checked with existing travel, reposition, and eligibility rules. If the changed time would conflict with another confirmed ride, show conflict estimate without exposing the other ride. The existing reviewed release/replacement flow preserves both bookings and never exchanges drivers mid-trip. Feasibility is an estimate, not a promise. |
| Early arrival | Do not move a confirmed pickup earlier. Passenger may explicitly request another time via the standard pickup form. |
| Delayed departure | Never postpone a to-airport booking based on a flight delay. Compute check-in risk from the earlier of scheduled and observed departure, less travel and check-in buffer. Earlier departure or inadequate time requires manual passenger review. |
| Cancelled, diverted, departed or unknown flight | Hold new pickup PIN, start and no-show reporting until passenger explicitly keeps, applies an eligible recommendation, or unlinks/coordinates manually. Driver may still release before pickup; support may use existing recovery rules. No automatic ride cancellation, charge or driver reassignment. In a near-pickup passenger cancellation while disruption review is active, flag a separate fee review; actual money is never charged. |
| Feed missing or stale | Unobserved or >30-minute-old observations are labelled unavailable. Previously unresolved disruption remains held even if data becomes stale or apparently recovers. Stale projected pickup cannot be applied; passenger can confirm manually. Mere feed absence/staleness without prior disruption does not itself prevent verified pickup. |
| Wrong flight, stale, invalid, replay | Exact synthetic reference, scheduled instant, airport, link generation, role, ride version, compatible status and event time validated. Future, out-of-order and >30-min-old observations rejected. Exact request replay returns prior receipt; changed payload conflicts. No mutation after start or terminal state. |
| Reminder alerts | Current actionable inbox: confirmations, eligible invitations, pending pickup, schedule and eligibility risks, backup/dispatch support, flight review/unavailable/delay, within 24h/1h and due reminders. Per-recipient deterministic IDs preserve read state while relevant; invalidated alerts disappear, including prior-driver notices when released. No identifying flight data or ride ID in invitations. 24h/1h are illustrative lead times. |

### Example
IAH → Katy ride 1:30 PM. Test arrival ETA moves to 1:30 from 12:45, terminal buffer 45 minutes. Proposed pickup is 2:15 PM. Until passenger confirms, 1:30 remains the booking. If the driver's next ride cannot fit a 2:15 pickup, existing schedule recovery finds a different eligible driver without cancelling the passenger booking or freeing a driver from another confirmed responsibility. Neither candidate availability nor pickup is guaranteed.

## Implementation and interfaces

Original AGPL implementation in `backend/pilot_flight.py`; authenticated session, optimistic version, SQLite transaction and existing audited ride actions in `pilot_market.py` and `community_market.py`. Private notification reconciliation in the same storage transaction after successful mutations and scheduler ticks. It is a **current-action inbox**, not external messaging, an immutable notification history or evidence of delivery. Inbox scope is current passenger, current assigned driver, reviewer where operational action is required, and an eligible invitee for its own invitation only. Read markers are idempotent and survive restart. No service fees, actual funds or flight provider calls added.

- `GET /flight-plans`: owner or reviewer; excludes completed/in-progress rides. Driver gets coarse advisory only in its current assignment.
- `POST /requests/{ride}/flight-plan`: owner, request ID, expected version, synthetic ref, scheduled time and buffer.
- `POST /requests/{ride}/flight-observation`: reviewer, version/idempotency, exact flight ref/airport/scheduled instant/link generation, observed time, status, estimated or actual time when applicable. Adapter contract accepts a normalized *reviewer test observation*, not an externally signed provider event.
- `POST /requests/{ride}/flight-decision`: owner, version and request ID, KEEP_PICKUP/APPLY_LATER_PICKUP/UNLINK. Uses the existing pickup-change transaction and acknowledgment; normal manual pickup route remains available but does not silently dismiss a flight hold.
- `GET /notifications`, `POST /notifications/{id}/read`: authenticated own current inbox only. No client-chosen recipient. Prior assignment alerts are retired.
- Old reviewer direct /flight mutation is blocked in authenticated pilot; retained only in legacy fabricated-actor demo. No bypass of consent.
- Pilot schema v3/v4 → v5; new buckets are additive, mode validated, demo stays v3. Rollback by restoring the private pre-upgrade snapshot with prior software; never downgrade SQLite user_version manually.

## Reference traceability
Verified the pinned Namma Yatri source at commit `37680c20dc90fdb775c93dfea6fa1d3df87b2433`:
- [Rider Tools.Notifications](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/Backend/app/rider-platform/rider-app/Main/src/Tools/Notifications.hs) — separate notification integration, configuration, registration tokens, scheduler types and delivery interfaces.
- [Provider Tools.Notifications](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/Backend/app/provider-platform/dynamic-offer-driver-app/Main/src/Tools/Notifications.hs) — scheduled acceptance, new allocation, cancellation, pickup-change and event-specific driver notification interfaces.
- [Mobility reference register](MOBILITY_REFERENCE_REVIEW.md) REF-09, REF-10 and REF-16, and DCC operational manual. Flight awareness is RideGuru-specific; no claim that upstream Namma Yatri supports these airport workflows. No copied Haskell or provider integrations.

## Verification and limitations
Run unit tests, `scripts/pilot_first_ride_smoke.py` and `scripts/review_browser_smoke.py` for the test drive. Added tests for late/early/conflicting arrival, delayed or early departure, cancellation/diversion/unknown, no-show/old PIN, stale or wrong events, role isolation, duplicate retries, schema upgrade, reminder/read persistence and prior driver access.

Production requires independently validated licensed airline data, provider authenticity and event IDs, multi-source delay uncertainty, explicit terminal/timezone policies, approved fee exceptions, operational support and backup capacity, notification opt-in/preferences, delivery/retry receipts, service level monitoring, data deletion/retention, indexed transactional storage and load testing. Current bounded test datastore still performs in-process scans. There is no automatic SMS, actual passenger arrival, flight guarantee, or deadline guarantee. No paid cloud service, new runtime dependency or public deployment.
