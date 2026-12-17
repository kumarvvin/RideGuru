# Functional completeness register — v0.9 evaluation

Evaluation against AeroRide master requirements v5.0, charter v1.0 and pinned
[Namma Yatri parity register](MOBILITY_REFERENCE_REVIEW.md). This is a code/evidence
assessment of the local community path, not a production launch checklist.
**S** = implemented and tested locally (limited synthetic workflow);
**P** = partial, with remaining functionality explicitly listed;
**N** = not active in the community path. Legacy prototype functions do not count.

| REF | Scope | v0.9 | Working evidence | Missing / next |
|---|---|---|---|---|
| 01 | Search/estimate/confirmation | P | Private request, qualified independent offers, selection, assignment | live addresses, on-demand, guest booking, more vehicle types |
| 02 | Driver verification | P | synthetic eligibility flags/expiry, cleanliness, capacity, safety hold | actual onboarding, renewals, document verification, photos, bank account |
| 03 | Eligible private offers | S | scoped invitations, independent bid, held anomaly review, concurrent accept | real users, expanded markets, informed choice and accessibility |
| 04 | Advance booking & schedule | P | versioning, locked price, conflict check, persistent assignment | live distance/traffic, robust rest/working hours, deposits |
| 05 | Cancellation accounting | P | passenger cancellation, review within 1h, release, no-show evidence | configured waiver/fee/compensation, ledger, dispute and refund |
| 06 | Release and replacement | P | released driver denied, locked fare, bounded eligible retry, support state | dedicated reserve supply and staffed fallback |
| 07 | Two-way and partial return | P | return advisory, cost/time and deadline comparison, own bid, no fake guarantee | real route matrix and traffic, profitable discount opt-in, interest watchlist |
| 08 | Airport pickup guidance | N | coarse route zones only | real terminal/curb zones, staging and permitted pickup, airport maps |
| 09 | Flight/readiness | P | mock flight feed; optional manual immigration/baggage/walking/ready and staleness | live flight/terminal/traffic feed, geofenced updates, notification |
| 10 | GPS/ETA/live sharing | P | driver approach/arrival and passenger manual status; privacy scope | GPS adapter, ETA, trusted share link, revocation, stale coordinate handling |
| 11 | Identity/PIN | P | sample vehicle and driver label, rider affirmative check, expiring and rate-limited PIN, verified start | real authenticated identity, vehicle plate/photo, in-person safety, credential security |
| 12 | SOS/reports/appeals | P | separate private category report, pre-start hold, acknowledgment/resolution; no automatic sanction | real SOS and emergency routing, staffed coverage, evidence, findings and appeal |
| 13 | Pricing/payments/receipts | P | locked synthetic itemized independent fare | simulated payment/refund/payout ledger and invoice; later approved actual cost, payment provider |
| 14 | Favorite driver/history | P | passenger requests + completed driver history | saved favorite, directed request with opt-in fallback, repeat booking, canceled/released driver history |
| 15 | Stops/luggage/accessibility | P | seat/luggage fit modeled sedan | taxi/van/SUV, child seat, wheelchair/service animals, extra stops and time |
| 16 | Ratings/feedback/masked contact | P | participant safety case and own report history | ordinary ratings, lost item, masked contact, dispute/appeal |
| 17 | Community governance | N (runtime) | repository proposal/review foundation separate from app | verified members, vote, proposal versions, rotating duty mandates, contribution ledger |
| 18 | Coverage/insurance/maintenance | P | eligibility flags and availability | real coverage period, evidence, insurer handoff, maintenance logs |
| 19 | Events/audit/admin/auth | P | durable audit, local mock outbox, synthetic role scope, ops desk | real notifications, identity, audit retention, evidence access, support queues |
| 20 | Transparent operating economics | P | zero commission, clearly illustrative fee | decision on sustainable cost recovery, funding, promotion reserve, actual accounting |
| 21 | Concierge, food, gifts, rental | N | legacy only | request, quote, merchant/order, substitution, authorized budget, deadline check, fulfillment, refund |
| 22 | Transit/interoperability | N | reference research | read-only transit integration, data rights, optional later expansion |
| 23 | Public impact dashboard | N | return advisory individual estimates | aggregated metrics, observed mileage/baseline, privacy thresholds and public reporting |
| 24 | Business tiers/rewards | N | legacy design only | service-delivered tiers, corporate billing, points, employer-approved eligibility; no hidden rebates |
| 25 | Cyber/governance | P | role checks, input validation, transactional consistency, CI/governance proposal | secure real auth, threat model, rate limiting, security tests, release protection, operational continuity |

## Master-specific gaps outside the reference matrix

- Actual aggregate ticket booking data (AeroTicket): supplier/access, only lawful
  privacy-preserving aggregates, actual bookings not speculative forecasts.
- AeroReady concierge: itinerary and deadline checks; goods policy, stores, catalog,
  substitutions, rental deposits/return, proof, partner API adapters, receipts.
- Enterprise marketplace: guest and business accounts, cart/checkout, multi-service
  orders, transaction ledger, billing, dispute/return/refund, loyalty and deals,
  retention and relationship-scoped access. All remain pending or only legacy.
- AI: production model not required for safe core; deterministic schedule and
  eligibility precede any recommendations. Offline evaluation, model cost,
  tool restrictions, citations to evidence; no autonomous financial or safety judgment.
- Full accessibility, multilingual interfaces, native/mobile background updates,
  notifications and resilience still need implementation and testing.

## Execution order (functional first)

1. **v0.9** pickup verification, arrival, coarse readiness, reports, trip history
   (this draft, safety advanced before community runtime).
2. **v0.10** simulated financial ledger, checkout, receipts, cancellation and
   refund/payout reconciliation; no real charges or fee-policy decisions.
3. **v0.11** customer/driver experience: saved/preferred drivers, repeat rides,
   additional vehicles, access needs, stops, ratings, lost-and-found and support.
4. **v0.12** airport integration abstractions, consented location/ETA, flight
   adapter and notifications; use synthetic or free permitted data until approved.
5. **v0.13** return efficiency: route alignment, driver consent, interest,
   economical offers, discount accounting and passenger flight protection.
6. **v0.14** concierge/merchant/order flows, business/executive service packages,
   rewards/deals, expense and privacy guardrails.
7. **v0.15** membership, contributor tasks, vote/mandates, finance controls,
   incident adjudication/appeal and continuity simulations.
8. Functional parity review, integrated acceptance/negative scenarios, UX audit.
   **Then** choose deployment/scale strategy (AWS or alternative) using measured
   workload, actual operations, budget and risk. Existing local backend is not
   production architecture. Real payments, real rides and operation need separate
   authorization; scale testing, security, actual permits and accountable response
   remain release gates.

Each increment must provide an explicit feature proposal, independent review
before merge, runnable acceptance tests and an honest evidence/limitations record.
Do not report percentage completion from count of rows; each row contains multiple
requirements with different complexity and operational gates.
