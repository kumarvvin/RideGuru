# Functional completeness register — v0.16 evaluation

Evaluation against master requirements v5.0, charter v1.0 and pinned
[Namma Yatri parity register](MOBILITY_REFERENCE_REVIEW.md). This is a code/evidence
assessment of the local community path, not a production launch checklist.
See [v0.12 measured readiness audit and v0.12.1 hardening](REVIEW_V0.12_READINESS.md) for current blockers and evidence. RideGuru is a general-purpose mobility platform; airport transfers remain the first implementation.
**S** = implemented and tested locally (limited synthetic workflow);
**P** = partial, with remaining functionality explicitly listed;
**N** = not active in the community path. Legacy prototype functions do not count.

| REF | Scope | v0.16 | Working evidence | Missing / next |
|---|---|---|---|---|
| 01 | Search/estimate/confirmation | P | Authenticated local passenger, private request, qualified independent offers, simulated checkout and assignment | live addresses, on-demand, guest booking, actual vehicle verification |
| 02 | Driver verification | P | local driver account and independent synthetic review/renewal, eligibility flags/expiry, cleanliness, capacity, reviewed safety hold/appeal | actual identity/background checks, real renewal/document verification, photos, bank account |
| 03 | Eligible private offers | S | scoped invitations, independent bid, held anomaly review, concurrent accept | real users, expanded markets, informed choice and accessibility |
| 04 | Advance booking & schedule | P | versioning, locked price, conflict check, persistent assignment | live distance/traffic, robust rest/working hours, deposits |
| 05 | Cancellation accounting | P | passenger cancellation, authorization void, review within 1h, disruption-specific review, release, no-show protection/evidence | configured waiver/fee/compensation, real dispute and settlement |
| 06 | Release and replacement | P | released driver denied, locked fare, bounded eligible retry, support state | dedicated reserve supply and staffed fallback |
| 07 | Two-way and partial return | P | private route-aware advisory, opt-in modeled return watch, scoped alerts and driver-selected return fare, completed-pair modeled impact, local mock-verified road matrix and offline assignment benchmark | actual road/traffic validation, passenger demand consent, measured mileage/cost, scaled dispatch, pooling and lawful promotion policy |
| 08 | Airport pickup guidance | N | coarse route zones, optional local OSRM preview | real terminal/curb zones, staging and permitted pickup, airport maps |
| 09 | Flight/readiness | P | validated synthetic flight adapter, passenger confirmation, disruption holds, check-in warnings, opt-in manual readiness, private reminders | licensed live flight/terminal/traffic feed, geofenced updates, external notification delivery |
| 10 | GPS/ETA/live sharing | P | driver approach/arrival, passenger status, opt-in ephemeral test GPS, staleness and revocation | device GPS validation, real ETA, map/navigation, trusted share link, multi-node location and notifications |
| 11 | Identity/PIN | P | sample vehicle and driver label, rider affirmative check, expiring and rate-limited PIN, verified start | real verified identity, vehicle plate/photo, in-person safety, credential security |
| 12 | SOS/reports/appeals | P | separate private category report, pre-start hold, acknowledgment/resolution; no automatic sanction | real SOS and emergency routing, staffed coverage, evidence, findings and appeal |
| 13 | Pricing/payments/receipts | P | locked fare, simulated checkout/capture, receipt, balanced refund/payout ledger | provider sandbox, settlement/reconciliation, actual cost/tax and compliant invoices |
| 14 | Favorite driver/history | P | passenger requests, completed driver history, saved driver with consent and explicit fallback, new repeat itinerary | full canceled/released driver history (private former-assignment support exists), actual identity and contact |
| 15 | Stops/luggage/accessibility | P | five modeled classes, reviewed synthetic child seat/access equipment, occupied cargo checks, bounded stops/time/distance | actual vehicle/child restraint/accessibility certification, service animal and real stop routing |
| 16 | Ratings/feedback/masked contact | P | private completion ratings, support cases/reopen, consented item category sharing, safety reports | staffed resolution and handoff, masked contact, actual dispute/appeal |
| 17 | Community governance | N (runtime) | repository proposal/review foundation separate from app | verified members, vote, proposal versions, rotating duty mandates, contribution ledger |
| 18 | Coverage/insurance/maintenance | P | eligibility flags and availability | real coverage period, evidence, insurer handoff, maintenance logs |
| 19 | Events/audit/admin/auth | P | durable audit, local mock outbox, scoped actionable inbox, authenticated local role scope, ops/finance desk | external notification transport and delivery receipts, identity proof and MFA/recovery, audit retention, evidence access, support queues |
| 20 | Transparent operating economics | P | zero commission, clearly illustrative fee | decision on sustainable cost recovery, funding, promotion reserve, actual accounting |
| 21 | Concierge, food, gifts, rental | N | legacy only | request, quote, merchant/order, substitution, authorized budget, deadline check, fulfillment, refund |
| 22 | Transit/interoperability | N | reference research | read-only transit integration, data rights, optional later expansion |
| 23 | Public impact dashboard | N | return advisory individual estimates | aggregated metrics, observed mileage/baseline, privacy thresholds and public reporting |
| 24 | Business tiers/rewards | N | legacy design only | service-delivered tiers, corporate billing, points, employer-approved eligibility; no hidden rebates |
| 25 | Cyber/governance | P | role checks, input validation, transactional consistency, CI/governance proposal | production auth, threat model, comprehensive rate limiting, security tests, release protection, operational continuity |

## Master-specific gaps outside the reference matrix

- Actual aggregate ticket booking data (AeroTicket): supplier/access, only lawful
  privacy-preserving aggregates, actual bookings not speculative forecasts.
- AeroReady concierge: itinerary and deadline checks; goods policy, stores, catalog,
  substitutions, rental deposits/return, proof, partner API adapters, receipts.
- Enterprise marketplace: guest and business accounts, cart/checkout, multi-service
  orders, real transaction settlement, multi-service billing, dispute/return/refund, loyalty and deals,
  retention and relationship-scoped access. Local synthetic ride payment ledger is active; the broader marketplace remains pending or legacy.
- AI: production model not required for safe core; deterministic schedule and
  eligibility precede any recommendations. Offline evaluation, model cost,
  tool restrictions, citations to evidence; no autonomous financial or safety judgment.
- Full accessibility, multilingual interfaces, native/mobile background updates,
  notifications and resilience still need implementation and testing.

## Execution order (production readiness follows the existing functional core)

1. **v0.9** pickup verification, arrival, coarse readiness, reports, trip history
   (prior draft, safety advanced before community runtime).
2. **v0.10** authenticated local test workflow, simulated ledger, checkout, receipts,
   void/refund/payout, scoped test location and local routing preview (draft/tested).
   No actual providers, charges or fee-policy decisions.
3. **v0.11** route-aware return advisory, optional H3, offline OR-Tools benchmark (draft/tested with fallback; actual dependencies/provider not verified).
4. **v0.12** customer/driver experience: saved/preferred drivers, repeat rides,
   additional vehicles, modeled access needs and stops (draft/tested).
   Ordinary ratings, lost-and-found and support workflow move to the next increment.
   **v0.12.1** readiness hardening and measured audit (proposal #19). Launch-blocking
   renewal, safety triage and no-show/PIN recovery must receive priority.
5. **v0.13** safety continuity and reviewed renewal, restrictions/appeal and booking recovery (draft/tested).
6. **v0.14** private trip ratings, service/support cases, consented item coordination (draft/tested).
7. **v0.15** synthetic normalized flight observations, explicit passenger pickup decisions, flight disruption protection and private reminders (draft/tested).
8. **v0.16** opt-in driver return watch, actual local synthetic inventory alerts, independently chosen return quote, checkout revalidation and completed-pair impact (draft/tested). Next validate core value against actual lawful operating baseline before broadening scope.
9. Follow the [production engineering plan](PRODUCTION_ENGINEERING_PLAN.md):
   PostgreSQL, security, provider sandbox payments, continuity, operations,
   performance validation and restricted launch gates.
10. Deferred until core readiness: concierge/merchant/order flows, business and
    executive services, rewards/deals, broader ride categories, membership,
    contribution marketplace and advanced governance/finance workflows.
    Preserve the full requirements backlog and separate governance controls.
11. Ongoing reference parity, integrated acceptance/negative cases and UX audit.
    No launch or actual passenger data without all applicable gates.

Each increment must provide an explicit feature proposal, independent review
before merge, runnable acceptance tests and an honest evidence/limitations record.
Do not report percentage completion from count of rows; each row contains multiple
requirements with different complexity and operational gates.
