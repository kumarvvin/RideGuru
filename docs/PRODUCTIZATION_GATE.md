# RideGuru — productization decision gate

## Recommendation
Go for controlled technical validation of the initial airport-transfer value proposition; no-go for commercial launch on the current code. v0.15 development CI passed 247 tests including HTTP/browser. v0.16's return watch moves from advice to an opt-in quote and paired completion attribution, not real-world proof. Existing requirements remain the backlog, but breadth must not displace the core outcome.

## Smallest valuable product
Houston airport advance bookings, verified driver and correct vehicle, safe dispatch, transparent fare, rider choice, secure checkout, return pairing, on-time pickup and staffed contingency. Defer concierge, rewards, general city rides and richer marketplaces until the core is proven. Do not use live passengers with the synthetic pilot or collect their information in this local test application.

## Evidence ladder and decision
1. **Synthetic functional proof (current):** closed-loop booking, return opt-in/offer, refusal, schedule conflict, flight disruption, no-show, release, reassign, cancellation, completion, ledger/restart; independent test review and recorded limitations. No commercial claim.
2. **Shadow validation:** before dispatch integration, obtain properly consented, minimized and authorized records from existing legally operated trips; compare recommendations offline against actual times, routes, occupancy, prices and wait. No automatic real ride allocation or real passenger PII in the development pilot. Sample target 50–100 trip opportunities including misses and adverse scenarios, not just matched successes. Use actual **booked** requests, not demand forecasts. No need to purchase bulk airline booking data for this proof.
3. **Production engineering:** isolate environment and credentials; production authentication, MFA/recovery, actual driver/vehicle/insurance evidence and expiry, address/traffic and permitted pickup navigation, signed provider events, payment provider sandbox + webhook idempotency, reconciliation/void/refunds, audited fee policy, data retention/threat model, accessibility and device testing. Move core transactional state to indexed durable storage with tested assignment/ledger invariants, backup/recovery/failover, reliable notification queues and on-call monitoring. Prove service-level/load targets; the current 100-request local cap and serial SQLite load/save are not production architecture.
4. **Operational authorization:** qualified independent reviewers, fully verified permissions and insurance for intended Houston airport service, staffed support and incident escalation, verified eligibility and safety processes, compliant payment/tax/privacy and documented refund/cancellation and backup capacity. Actual applicability and costs require regulator, airport, insurer and professional validation. No paid/public launch until gates are signed off. The open-source community can contribute code but cannot replace named accountable operating duties.
5. **Restricted lawful pilot, only after previous gates:** measured real rides in a bounded geography with human oversight and rollback/stop triggers. Start narrow, compare against baseline, decide whether to extend or discontinue.

## Proposed pilot decision metrics (targets, not measured outcomes)
Define cohorts before measurement; compare similar airport/direction, window, route, vehicle and passenger capacity. Include all opportunities, releases, failed matches and empty departures. Record consented measured mileage, wait, paid time, payout, cost and actual fare with baseline from comparable completed trips.

| Metric | Proposed target / criterion |
|---|---|
| Eligible return opportunity conversion | ≥20% of observed eligible outbound opportunities lead to completed paid return; investigate supply/demand thinness |
| Empty miles per completed outbound cycle | ≥15% less versus matched baseline (count empty repositioning and continuations, not just paid miles); report actual physical miles separately |
| Driver net/hour | ≥10% improvement over comparable baseline after fuel/vehicle/time costs and waiting, with no coercive pricing |
| Customer fare | Lower actual total on matched return cohort than comparable baseline (include all fees; never advertise an unverified reference fare) |
| Airport punctuality | No optimizer-caused missed flights or abandoned confirmed pickups; proposed ≥98% on-time, review every late case and grace definition |
| Safety / payment / data | Zero unresolved critical incidents, authorization/ledger mismatches or private data leaks; stop affected service immediately and investigate |
| Operating viability | Revenue/cost recovery covers measured payment, insurance, support, hosting and reserves; review by independent community/qualified operators. No assumed commission, hidden charges or compensation model |

Targets may be adjusted before a pilot using real baseline to ensure a fair test; they are decision criteria, not predictions. If return liquidity, realized economics, reliability or responsible operations fail, stop expansion, adjust or reconsider the concept. Do not claim impact from synthetic metrics, pair counts alone or miles converted on the same road.

## Cost control
No new AWS resources or paid providers for v0.16. Use synthetic and authorized offline evaluation, then budget the smallest operational deployment with real quotes and explicit cost caps. Do not confuse zero development cloud cost with a costless ride platform.
