# v0.7.1 draft — complementary return advisory

Status: synthetic development only, stacked on [recovery PR #5](https://github.com/kumarvvin/RideGuru/pull/5). Governed by [proposal #6](https://github.com/kumarvvin/RideGuru/issues/6). No cloud, paid APIs or payment/funding rules. This is not production readiness, automatic dispatch or guaranteed demand.

## Requirements traceability

Master v5.0 RET-01 (partial), RET-02 (bounded/no forecast), RET-03 (advisory), RET-05 (own confirmed drop-off as intent evidence), RET-06 (driver-level incremental value only), REF-07 and REF-20 of the proposed mobility reference matrix. Namma Yatri's pinned [allocator driver pool](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/Backend/app/provider-platform/dynamic-offer-driver-app/Main/src/SharedLogic/Allocator/Jobs/SendSearchRequestToDrivers/Handle/Internal/DriverPoolUnified.hs) provides source-level precedent for go-home and candidate eligibility ranking. RideGuru uses its own implementation; no upstream code copied, and no claim of upstream end-to-end parity. The historical return optimizer remains unchanged but is not called because its commission/fare-floor model is not the community policy.

| Capability | Evidence |
|---|---|
| RET-01 | Driver's own eligible outbound trip (or completed within 30 minutes with presence declaration), selected destination, maximum wait, latest arrival, own cents/mile and time value, minimum incremental benefit. No independent reposition-only intent yet. |
| RET-02 | Actual scoped active invitations only. No numerical conversion probabilities or speculative wait. Recalculate manually at material changes or the earlier of 10 minutes and offered invitation expiry; no background worker. |
| RET-03 | Select full return to same destination or explicitly modeled intermediate IAH–Galveston corridor. Coarse pickup/wait window, latest arrival, paid/empty/physical miles, projected driver net/hour for return and whole cycle, certainty and expiry. Explicit private bid through existing flow. |
| RET-05 | Own outbound assignment provides evidence of planned airport position; actual GPS and airport staging rules unverified. No offer generation out of thin air. |
| RET-06 | Compare own return payout minus own vehicle cost and value of time; protect itinerary, future assignments and eligibility. No financial allocation, group fare guidance, automatic discount or platform contribution calculation. |

## Workflow and privacy

Driver-only GET /return-anchors and POST /return-plan. Choose owned outbound ride, destination, deadline and maximum wait; enter private example costs and hypothetical payout. Use own offered fare if already submitted, or unchanged replacement/confirmed driver fare where appropriate. Validate booking state and eligibility on each request under existing process lock. Candidate selection does not expose other driver prices, exact unassigned pickup or raw booking ID; projections use the same coarse hour as the invitation. Entire coarse hour must fit the wait limit and schedule, so some actual feasible rides are deliberately excluded. No options from expired invites, safety-hold, unreviewed anomalous bids, inaccessible routes, or rides assigned to another driver. Recent completed anchor requires affirmative airport presence. Conservative virtual interval spans waiting, paid leg and empty continuation; includes 20-minute turnaround and preserves future repositioning feasibility. Driver's existing confirmed inbound commitment wins regardless of value. If a commitment cannot fit, show COMMITMENT_REVIEW, not a competing recommendation. If leaving empty misses deadline, show DEADLINE_UNREACHABLE. Where no live candidate adds value, recommend leaving only if compatible with commitments; no guarantee that a future passenger will appear.

Driver can explicitly submit own private offer using existing acceptance flow; UI recalculates before submit. Passenger accepts before assignment. No unseen auto-claim, no automatic fare reduction, no direct connection to legacy discount/commission functions. UI provides option to navigate to a replacement invitation, still subject to current locked fare and race checks. Planned times aren't flight or traffic estimates. If already-started ride timing is uncertain, do not suggest risky alternatives.

## Example (synthetic, cents rounded)

Galveston → IAH modeled 71 mi, 90 min, independent $100 driver fare. Return to Galveston: 71 mi empty (vehicle cost $31.95 at driver-entered $0.45/mi). Eligible independent $85 hypothetical return fare on full return would convert 71 empty mi to paid mi, not reduce that driver's physical 71 return miles. Partial return to Clear Lake converts 43 mi to paid and leaves 28 mi empty, still 71 modeled total physical miles. Wait, turnaround and remaining driving time are all included in conservative home-arrival and net/hour estimates. A motorist's actual physical-mile or emissions reduction cannot be inferred from this calculation. Network impact requires comparable unpaired baseline and observed travel. No real payout. Passenger value depends on an actual accepted independent offer; scenario is not a market quote.

## Verification and pending work

- 44 community unit tests pass (16 new, 28 prior).
- HTTP smoke covers request/offer, anomaly review, release and replacement, return advisory and unchanged booking state.
- Full suite: 156 tests pass; one historical serialization test blocked by missing boto3 in local environment. Python compile and JS syntax pass. No browser interaction testing.
- No fall-through into legacy mandatory commission, no payments or cost model decision. 
- Actual route matrix, live flight and traffic, declared unanchored intent, detour limits, real rest/fatigue/airport restrictions, demand calibration, consented watchlist and targeted discount notification workflow, verified savings/subsidy economics, durable assignment/dispatch, aggregate impact measurement, mobile UI and real operational/safety approvals remain pending. No multi-party pooling. No externally delivered alerts or autonomous polling; do not hold drivers speculatively.
- Must receive independent scope and code review. Draft stacked PR; current default branch not modified.
