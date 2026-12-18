# v0.9 draft — pickup coordination and safety workflow

[Feature proposal #10](https://github.com/kumarvvin/RideGuru/issues/10).
Stacked on [v0.8](https://github.com/kumarvvin/RideGuru/pull/9).
Functional-first implementation; no cloud spending or real operations.
See the [functional gap register](FUNCTIONAL_COMPLETENESS.md) for all REF-01–25
and enterprise, community and master-specific features.

## Requirements and Namma Yatri source reference

Master v5.0 DRV-04, SYNC-01/02/03/05, SAFE-02/03/04/06 and INC-01/02/03
(partial); REF-09/10/11/12/14/16/19. Actual upstream files reviewed at
[37680c20dc90fdb775c93dfea6fa1d3df87b2433](https://github.com/nammayatri/nammayatri/tree/37680c20dc90fdb775c93dfea6fa1d3df87b2433):
- [StartRide.hs](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/Backend/app/provider-platform/dynamic-offer-driver-app/Main/src/Domain/Action/UI/Ride/StartRide.hs)
  lines 121, 277–300: explicit ride OTP, start rate limiting, credential validation
  before actual trip start; their configurable OTP-less pathways are not copied.
- [Sos.hs](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/Backend/app/rider-platform/rider-app/Main/src/Domain/Action/UI/Sos.hs):
  separate safety case infrastructure and location/emergency integrations.
- [Ride flow](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/docs/backend/06-ride-flow.md):
  booking vs ride lifecycle and reassignment states. Independent Python
  implementation, no upstream code reused; not full upstream parity.

## New behavior

- Assigned driver reports en route and arrival. Arrive only within 30 minutes
  before scheduled pickup; no claim while other ride in progress. Passenger shares
  manually selected, revocable readiness (immigration, baggage, walking, ready or
  waiting at home) with assigned driver; freshness 15 minutes. Driver status
  becomes stale after 30 minutes. No precise GPS or inferred immigration status.
- Fabricated driver/vehicle/plate label shown only after assignment. Passenger
  affirms identity match and requests a random six-digit PIN after fresh arrival.
  PIN returned once, expires after 10 minutes, no raw code in durable data or audit.
  Salted PBKDF2 digest in local storage. At most 3 issues and 5 failed attempts
  per assignment; 30-second issuance cooldown; wrong PIN attempt commits and
  replays once. PIN invalid on changed pickup, case hold, release, reissue,
  no-show, completion or expiration. Rescheduled same assignment keeps budgets.
  Ride cannot start before scheduled time, while another ride conflicts, if
  ineligible, during pending schedule/safety hold, or without PIN.
- No-show requires arrival, confirmed pickup, contact attempt and full grace
  from later of scheduled pickup and reported arrival. It flags support only,
  never automatically cancels or charges.
- Private participant safety reports with categories, timestamps and case
  transitions OPEN → ACKNOWLEDGED → RESOLVED. Reviewer can acknowledge/referral,
  resolve only after acknowledgment. Safety categories (not "OTHER") require
  pre-start review and invalidate PIN; resolution is simulated, not factual
  adjudication. Active rides are never automatically terminated. No automatic
  sanctions or accusations. Reports not exposed to other actor, reviewer has
  limited view; reviewer cannot bypass PIN. No SMS, 911 call, trusted contact,
  real responder or actual claim of safety.
- Completed driver history scoped by assigned driver, passenger request history
  retained; no final payment or real receipt.
- SQLite logical schema v2; additive migration from v1 preserves existing ride
  history; existing assigned rides require new verification, old already-running
  rides may complete without claiming a verified start. Unknown versions fail closed.

## Validation

66 community tests (12 additional); v0.8 and journey HTTP smoke tests pass,
including server restart, role isolation, actual wrong-PIN rejection, report
workflow and completion. Python compile and JS syntax pass. Full suite:
178 tests pass, one historical test blocked locally by absent optional boto3.
No browser interaction test, real GPS, actual emergency response or independent
code approval. No production deployment and no funds moved. Existing local
test identity selector is not authentication; digest alone is not adequate
production secret protection, real credentials and threat model needed.

## Deliberate limitations

Manual reports are not proof of location or conduct. The reviewer role is a
fabricated sandbox actor, not an independently staffed responder. Before live
operations: verified driver identity/vehicle plate/photo, actual identity and
secure transport, emergency response, evidence handling, independent review
and appeals, actual insurer/coverage, rate limits and protection against abuse.
Former released drivers lose itinerary; separate former-participant report
access and evidence history remain future work. Live tracking is not implemented.
No real emergency services are contacted. Do not use this demo for actual travel.
