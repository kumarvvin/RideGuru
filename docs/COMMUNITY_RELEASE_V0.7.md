# v0.7 draft — airport recovery and safe ride release
Status: local synthetic implementation under independent review; no live ride, no payment, no cloud. Proposal [#1](https://github.com/kumarvvin/RideGuru/issues/1). Reference baseline proposal [#3](https://github.com/kumarvvin/RideGuru/issues/3).

## What changed
- Route-aware conservative local itinerary feasibility using illustrative corridor travel time, 20-minute turnaround, repositioning through the known airport, and fail-closed unknown cross-airport transitions. An overdue pickup or stale running-ride ETA is not treated as a completed ride. A recently completed trip remains an itinerary location anchor. No actual traffic, route or flight API.
- Passenger can propose a new pickup; mock reviewer flight updates only apply to inbound pickups and never advance confirmed time automatically. Early arrival is advisory. Assigned driver must confirm a revised pickup if feasible; no silent commitment. Stale/future, out-of-order and mismatched revision events reject. An already running ride can report estimated completion changes.
- Driver can explicitly release an unstarted booking with reason; passenger reservation and exact locked price remain. Prior driver cannot bid again or see assignment. Scoped backup invitation exposes independent locked driver earnings, not competing bids or rider identity. Eligible replacement can accept once, atomically. If nobody can take it, support state is visible; reviewer can retry. Previously reviewed anomalous fare is not automatically approved for another driver.
- Passenger cancellation allowed only before start; no money is collected, one-hour cutoff records a policy-review flag only for eligible confirmed late cancellations. A driver-reported no-show is support evidence only, not automatic cancellation or fee. No policy adopted on fee amounts or funding.
- Synthetic status start/completion only to exercise running-ride invariants (not real proof of pickup or identity). No mid-trip driver release, cancellation or exchange. No after-start payment settlement.
- Local UI for both riders, drivers and reviewer; manual refresh, no real alert delivery.

## Source-level traceability
Namma Yatri revision [37680c20dc90fdb775c93dfea6fa1d3df87b2433](https://github.com/nammayatri/nammayatri/tree/37680c20dc90fdb775c93dfea6fa1d3df87b2433): rider Cancel.hs and Confirm.hs in Backend/app/rider-platform/rider-app/Main/src/Domain/Action/UI; driver allocator DriverPoolUnified.hs in Backend/app/provider-platform/dynamic-offer-driver-app/Main/src/SharedLogic/Allocator/Jobs/SendSearchRequestToDrivers/Handle/Internal. Patterns: eligibility recheck, explicit cancellation and confirmation, private candidate invitations. Flight-aware recovery and preserved passenger commitment are RideGuru extensions; no upstream code copied. REF-04/05/06/07/09 of the proposed reference matrix. Only directional feasibility, not automatic two-way optimization or discount decisions, is implemented.

## Reproducible tests
Run `python -m unittest discover -s tests -p 'test_community*.py' -v`, `python scripts/community_smoke.py`, and `python -m compileall -q backend community_local.py`.
- 28 community unit tests pass (13 new recovery tests, 15 existing).
- Local HTTP smoke passes booking, anomalous fare hold/manual review, scoped access, release and replacement with preserved fare.
- UI JavaScript syntax check passes. Browser visual/interaction testing not performed.
- Full suite: 140 passed, one historical serialization dependency error (boto3 is unavailable locally). CI is configured to install development dependencies.

Example: driver A Katy -> IAH at +60 minutes, ETA +120, IAH -> Katy at +150 passes with 20-min buffer. First pickup shifts +45 minutes, ETA +165, earliest next +185; conflict. Release second ride, preserve first, driver B accepts second for same fare. If inbound ready time also shifts +45 and both revised trips feasible, driver A can confirm both rather than release. A pending shift is not confirmed until acknowledged. If nobody is eligible, support state remains visibly unresolved.

## Remaining limitations
In-memory single process, test identities only, no durable event delivery, no live flight tracking, insurance, permit, real identity, rate policy, payment, PIN, or real incident response. No verified current driver location/historical traffic; repositioning is conservative and illustrative, not a guarantee. Simulated state is refreshed on HTTP requests, not background workers; support escalation has no staff or notification integration. Driver self-reported no-show is unverified. No automatic ride switching, deals, dynamic pricing, waiting/return advice, actual payout, automated driver release, or pool grouping. No route-provider accuracy or security/load assurance. Actual stage, verified evidence, cancellation charges, insurance and operator policies remain deferred. No deploy/merge before required approval.
