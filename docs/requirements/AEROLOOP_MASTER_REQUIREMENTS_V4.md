<!-- Source: AeroLoop Master Requirements v4.0 (December 12, 2026), converted from the owner's Word document. Vendor email addresses removed. Newer rules in docs/PROJECT_CONTEXT.md and the issue tracker take precedence. -->

# AeroLoop Master Requirements v4.0

Airport-exclusive ride aggregation, intelligent two-way matching and traveler convenience marketplace.

| **Document control**      | **Details**                                                         |
|---------------------------|---------------------------------------------------------------------|
| Version                   | 4.0 — enterprise marketplace / v0.5 sandbox baseline                |
| Date                      | December 12, 2026                                                   |
| Audience                  | Founders, product, engineering, operations, compliance and partners |
| Initial market assumption | Houston IAH; Katy/West Houston and Galveston modeled; HOU expansion |
| Status                    | Design baseline; v0.5 sandbox only; no commercial launch approval   |

## Executive intent

Connect passengers with approved drivers for scheduled airport transfers; fill otherwise empty journeys, offer lower-cost shared or flexible rides, synchronize airport readiness, and coordinate travel-related shopping, meals, gifting and rentals. Protect every confirmed trip while maximizing net driver earnings and maintaining sustainable platform economics.

## Reading guide

Sections 01–53 preserve the enterprise marketplace baseline. Sections 54–60 add service packages, corporate travel, reward accounting, observed ticket intelligence, partner outreach, cloud comparison and acceptance gates. Newer explicit rules take precedence. P0 is mandatory for each enabled paid service; P1/P2 remain tracked. Earlier implementation counts are superseded by Section 60.

SECTION 01

# Product scope & business model

Airport-exclusive transport; travel-related commerce is an optional extension, not a separate general-purpose delivery network.

## Stakeholders and value proposition

| **Actor**                 | **Value / responsibility**                                                                                               |
|---------------------------|--------------------------------------------------------------------------------------------------------------------------|
| Passenger / guest         | Reliable upfront fares; preferred drivers, family booking, flight-aware pickup; opt-in savings and shopping.             |
| Driver / fleet            | Choose rides and paired packages; set availability, minimum payout and detours; more paid miles, transparent settlement. |
| Merchant / rental partner | Prepaid orders, travel packages, readiness updates and pickup/return verification.                                       |
| Travel / event partner    | Group booking links, hotel and wedding transport, corporate billing subject to contracts.                                |
| Operations / compliance   | Dispatch, exceptions, safety, screening, reconciliation, airport rules and audit.                                        |

## Service catalogue

Private, preferred-driver, round-trip, flexible-window, Loop Saver (paired), Flash (unused journey), TagAlong (consented sharing), premium / accessible / group vehicles. Concierge: AeroReady shopping, AeroMeal, AeroFood/Grocery, AeroGift, AeroRent, AeroStop, AeroAssist and AeroHome.

## Launch boundaries

- P0 = required for controlled pilot; P1 = after safety/reliability gates; P2 = expansion. No paid live rides before regulatory and insurance approval.

- No autonomous purchasing, off-app payment, unapproved substitutions or mandatory driver exclusivity. No general non-airport passenger trips in launch scope.

- Houston corridor is an assumption, not a committed geography. No guarantee of savings, driver earnings or partner availability.

## Success measures (proposed targets)

On-time pickup ≥98%; fulfilled confirmed bookings ≥99%; paired eligible journeys ≥60%; deadhead-mile reduction ≥30%; net hourly driver earnings +25%; positive contribution margin; customer savings on comparable flexible rides ≥20%. Baseline via pilot; report denominators and confidence intervals.

SECTION 02

# Passenger requirements

A single booking experience for departure, arrival, round trip, group travel and optional services.

| **ID / priority** | **Requirement & acceptance condition**                                                                                                                    |
|-------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------|
| PAX-01 / P0       | Account or guest booking for self/others; OTP, accessible UI, contact consent, guest SMS link. Guest can access itinerary without installing app.         |
| PAX-02 / P0       | Search using airport, flight/date, origin/destination, parties, seats, luggage dimensions, child-seat/accessibility needs; show compatible vehicles only. |
| PAX-03 / P0       | Quote itemized fare, taxes, toll/airport fee treatment, policy, pickup window and expiry. Confirm price, authorization and assigned capacity atomically.  |
| PAX-04 / P0       | Advance and round-trip reservations; each leg independent; preferred driver request plus customer-approved backup option.                                 |
| PAX-05 / P0       | Flight-aware ETA, correct terminal/pickup zone, driver photo/plate, in-app status, masked chat/call, PIN, receipt and ratings.                            |
| PAX-06 / P0       | Modify, cancel, reschedule or request help; display fee/refund before confirmation; preserve history and affected-leg details.                            |
| PAX-07 / P1       | Flexible pickup / waitlist / flash offers with expiry and terms; opt-in TagAlong with detour, price, seat and luggage limits.                             |
| PAX-08 / P1       | Optional trip purpose; personalized checklist, meal packs, product requests, gifts, rentals and stops; approve items and fees independently.              |
| PAX-09 / P1       | Travel profile, trusted driver circle, accessibility and language preferences, family tracking links, Apple/Google calendar and wallet pass.              |
| PAX-10 / P2       | Multi-city itinerary, flight email import with consent, parking comparison, hotel coordination, loyalty, eSIM and destination referrals.                  |

## Core booking acceptance

Given a scheduled flight and a valid route, the app returns feasible quotes; a selected offer is not confirmed until payment and capacity are secured. Duplicate submission produces one booking. If preferred driver declines, offer backup rather than silently switch if preference is mandatory.

SECTION 03

# Driver, fleet & dispatch requirements

A driver is an independent marketplace participant who controls accepted commitments and optional work.

| **ID / priority** | **Requirement & acceptance condition**                                                                                                                                 |
|-------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| DRV-01 / P0       | Register identity, license, vehicle, insurance, screening/MVR, bank payout and required airport permits. Ops approves; expired or suspended records block assignments. |
| DRV-02 / P0       | Publish working hours, base zone, vehicle capacity, breaks and minimum acceptable payout; accept/decline ride or package before expiry.                                |
| DRV-03 / P0       | Show pickup window, generalized route, total/deadhead miles, estimated duration, gross fare, fees, payout and estimated net before acceptance.                         |
| DRV-04 / P0       | Driver workflow: accepted, en route, staged, arrived, PIN verified, onboard, complete. GPS evidence; emergency support; no manual location updates while driving.      |
| DRV-05 / P0       | Earnings ledger, tips, waiting/cancellation pay, tolls, itemized deductions, payout status, appeal and incident reporting.                                             |
| DRV-06 / P1       | Ride exchange, paired offers, homebound matching, preferred customers, schedule calendar, paid-mile ratio, mileage and expense exports.                                |
| DRV-07 / P1       | Opt in to collection, shopping, stops, sharing, rental returns; show fees, extra time/miles and cargo capacity; no personal-money requirement.                         |
| DRV-08 / P2       | Fleet roles, multiple vehicles, driver referral/booking links, EV charging and maintenance reminders, external calendar availability blocks.                           |
| OPS-01 / P0       | Live dispatch queue with filters, manual reassignment, cancellation/refund review, driver checks, airport configuration and contact escalation.                        |
| OPS-02 / P0       | Role-based permissions, immutable action history, emergency escalation, reconciliation and support SLAs; operator changes require reason codes.                        |

## Driver acceptance

A confirmed assignment cannot overlap another commitment. Rejection before acceptance is not penalized. Reliability scoring excludes verified emergencies, airline disruptions and legitimate safety refusals; adverse decisions require review and appeal.

SECTION 04

# Airport journey & AeroSync

Coordinate the passenger and driver readiness, not only vehicle GPS.

| **Stage**                 | **Passenger view / driver action**                                                                                           |
|---------------------------|------------------------------------------------------------------------------------------------------------------------------|
| Before departure          | Recommended home pickup from flight cutoff, traffic percentile, terminal and loading buffer. Driver sees readiness/ETA only. |
| Flight in progress        | Track flight number/date, gate arrival, changes and latest confirmed status. No passenger location needed in flight.         |
| International arrival     | Passenger can confirm deplaning, immigration, baggage, customs, walking to pickup. Domestic skips immigration/customs.       |
| Readiness prediction      | Estimate remaining time and uncertainty; dispatch from legal staging only when readiness and driver ETA align.               |
| Curbside / meet-and-greet | Show permitted pickup zone, directions, car/plate, PIN and accessible alternatives. No unauthorized curb waiting.            |
| Onboard / destination     | Track trip with consent; family link expires; complete with receipt and next driver schedule recalculation.                  |

| **ID / priority** | **Requirement & acceptance condition**                                                                                                                                          |
|-------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| SYNC-01 / P0      | Location sharing is opt-in, booking-scoped and revocable; coarse status fallback. Hide previous passenger details; expire link and stop live access at completion/cancellation. |
| SYNC-02 / P0      | Display confirmed / estimated / stale with timestamp; GPS cannot reliably determine immigration or baggage status indoors. One-tap milestones and SMS fallback.                 |
| SYNC-03 / P0      | Detect flight, traffic, terminal or readiness changes; re-evaluate pickup and downstream commitments; notify both parties without changing locked fare.                         |
| SYNC-04 / P1      | Indoor maps if licensed/available, lock-screen ETA, multilingual guest link, airport pickup photos, cached itinerary and battery/offline recovery.                              |

## Synchronization example

Passenger estimates 20 minutes until ready; driver needs 8 minutes to reach legal pickup. Hold dispatch approximately 12 minutes, adjusted for uncertainty and airport rules. Do not promise exact indoor positioning or force unsafe waiting.

SECTION 05

# Two-way matching & pricing features

Treat paid rides, empty repositioning, shared seats and eligible collection tasks as time-bounded inventory.

| **ID / priority** | **Requirement & acceptance condition**                                                                                                                                                 |
|-------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| MATCH-01 / P0     | Match outbound airport drop with inbound airport pickup before departure where feasible. Evaluate corridor, vehicle, time windows, flight uncertainty, staging and return destination. |
| MATCH-02 / P0     | Publish offers with TTL and atomic assignment. If one leg cancels, preserve other leg and fare; re-optimize remaining capacity independently.                                          |
| MATCH-03 / P0     | Driver can accept a single trip or feasible package; store binding per-leg payout and schedule version. Unmatched confirmed ride remains service obligation.                           |
| MATCH-04 / P1     | TagAlong requires all-party consent, seats AND luggage capacity, compatible flight deadlines and max detour; no repricing confirmed passenger if partner cancels.                      |
| MATCH-05 / P1     | Flash deals for verified empty movements; dynamically discount only before safe cutoff and above payout/contribution floors; no phantom availability.                                  |
| MATCH-06 / P1     | Ride exchange ranks future opportunities by projected net hourly earnings, deadhead miles and reliability; driver controls acceptance.                                                 |
| MATCH-07 / P2     | Cross-airport and homebound planning, flexible fare waitlist, neighborhood/event group matching, demand-aware repositioning.                                                           |

## Illustrative economics — paired cycle

| **Measure**                   | **Unpaired** | **Paired**      |
|-------------------------------|--------------|-----------------|
| Customer fares                | \$60         | \$60 + \$45     |
| Commission assumption         | 25%          | 15%             |
| Driver payout                 | \$45         | \$89.25         |
| Vehicle cost (60 mi × \$0.35) | \$21         | \$21            |
| Net before tax / other costs  | \$24         | \$68.25         |
| Duration / net hourly         | 2h / \$12    | 2.25h / \$30.33 |

Example only; matching rates, costs and competitor commission are assumptions, not evidence. Report net per full online/working hour including waiting and repositioning.

SECTION 06

# AeroReady & concierge commerce

A customer can request an item using natural language, photo, link, size, quantity, budget, deadline and substitution preferences.

| **ID / priority** | **Requirement & acceptance condition**                                                                                                                                           |
|-------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| COM-01 / P1       | Optional “Need anything before you leave / when you arrive?”; customer can request gloves, chargers, gifts, travel snacks, groceries or other allowed goods.                     |
| COM-02 / P1       | Collect prepaid orders using authorized pickup code; merchant readiness and cargo verified before dispatch. Separate shopping tasks require opt-in and explicit budget.          |
| COM-03 / P1       | Travel meal packs: solid portable foods, dietary/allergen disclosures from merchant, safe holding and route; warn about airport/airline/destination restrictions.                |
| COM-04 / P1       | Scheduled dining/shopping/comfort stops, meet-and-greet and luggage assistance. Quote extra time, detour and cost before confirmation.                                           |
| COM-05 / P1       | If task conflicts with ride deadline, reject or offer separate authorized delivery; keep ride confirmed. Independent order cancellation and refunds.                             |
| COM-06 / P2       | Partner ordering, product inventory, approved substitution, digital receipts and proof of collection/delivery. No driver personal cash; controlled authorization where approved. |
| COM-07 / P2       | AeroRent reserves rental dates, size/fit, deposit, delivery/return, condition evidence and reminders; merchant owns rental terms and claims process.                             |
| COM-08 / P2       | Merchant dashboard: catalogue, travel packages, stock/readiness, service area, price, cancellation terms, settlements and quality feedback.                                      |

## Traveler-specific recommendations

| **Trip purpose**                 | **Examples**                                                                                     |
|----------------------------------|--------------------------------------------------------------------------------------------------|
| Wedding / family visit           | Registry gifts, flowers, sweets, formalwear, tailoring, event guest ride link.                   |
| Sport / vacation                 | Golf, cricket, skiing, cycling rentals; gloves, gear, sunscreen; compare baggage cost vs rental. |
| Business / students              | Printing, chargers, formalwear, workspace referrals, dorm essentials.                            |
| Family / senior / returning home | Child seats, mobility equipment, accessible rides, meal packs, groceries, pet pickup.            |

SECTION 07

# Traveler journeys & partner channels

Convenience services must attach to an airport journey or itinerary; use partners for unsupported tasks.

## Journey A — departure with forgotten items

Customer flying to Colorado requests adult/child winter gloves and packed sandwiches. Concierge resolves size, budget and dietary constraints; verifies merchant pickup slot; compares driver collection vs separate delivery; customer approves; driver accepts paid task. Deadline is airport arrival minus travel and safety buffer. If stock or readiness fails, preserve ride and refund/offer alternative.

## Journey B — arrival after international flight

Customer imports itinerary, requests preferred driver, dinner and groceries. Flight delay updates pickup. Merchant preparation is deferred where supported. Passenger confirms baggage/customs progress. Driver dispatched when feasible; delayed food collection goes to a partner if needed. Receipts separate ride and products.

## Journey C — wedding / sports trip

Organizer shares private booking link. Guests opt into shared rides; each booking stays independent. Gift registry link, flowers, formalwear or sports rental collected at destination; rental return coordinated with departure ride or separate delivery.

| **ID / priority** | **Requirement & acceptance condition**                                                                                                                                                |
|-------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| PART-01 / P1      | Hotels, wedding planners, residential communities, sports organizers and travel agencies receive booking links/QRs; consent-based groups, no exposure of unrelated passenger records. |
| PART-02 / P2      | Partner dashboard with guest invitation, arrival windows, status and authorized billing; group discounts/referrals logged and attributed.                                             |
| PART-03 / P2      | Corporate accounts with policy limits, cost centers, receipts, role-based approval and export. Loyalty and optional memberships, no mandatory driver fee.                             |
| PART-04 / P2      | Multi-city arrival/departure bundles; eligible equipment rental and baggage cost comparison; no unsupported provider availability claims.                                             |

## Merchant quality gates

Validate legal merchant, pickup hours, allowed items, fulfillment and cancellation terms, proof of custody, allergen data source, food-temperature responsibilities, return/deposit liability, and escalation contacts.

SECTION 08

# Disruption & cancellation policy

Proposed, configurable launch policy. Fee basis is transport subtotal, excluding pass-through charges and merchandise. Use latest communicated pickup time; never retroactively penalize. See §28 for boundaries and examples.

| **Condition**                                         | **Proposed response / charge**                                                               |
|-------------------------------------------------------|----------------------------------------------------------------------------------------------|
| Customer cancels \>60 min                             | Free; release capacity and replan.                                                           |
| Customer cancels 31–60 min                            | 25% of fare; eligible driver receives fee.                                                   |
| Customer cancels 1–30 min                             | 50% of fare; eligible driver receives fee.                                                   |
| Driver arrived / verified no-show                     | 75% after agreed pickup and grace; evidence required.                                        |
| Verified airline cancellation / qualifying disruption | Free rebook/refund; capped platform-funded driver costs when eligible.                       |
| Driver or platform fault                              | No customer fee; urgent backup search; refund if not fulfilled.                              |
| No assigned driver / safety exception                 | No fee, subject to documented review; do not penalize legitimate emergency.                  |
| Comparable replacement booking                        | Proposed 50% cancellation-fee rebate after replacement confirmed; no duplicate compensation. |

## Waiting allowances — proposed

Home/hotel: 15 min after agreed pickup; domestic airport: 45 min and international: 90 min after gate arrival, subject to agreed ready/pickup time and allowed staging; shared pickup: 10 min. Paid extension proposed \$0.50/min with informed consent; no charge for driver early arrival. Offer reassignment first for verified airport delays.

## Recovery priorities

Detect risk → freeze affected assignments → find internal backup → licensed operator → approved Uber/Lyft integration → human dispatch. Never promise a replacement before confirmation. If unavailable, notify customer early, refund and apply published recovery policy. No unlimited missed-flight liability promise.

## Acceptance

A passenger cancel at T−45 produces exactly one 25% fee when eligible; verified flight cancellation produces no customer fee; driver cancellation does not cancel the booking until recovery decision; all transitions and overrides auditable.

SECTION 09

# Exception matrix & recovery workflows

Each event produces an idempotent action, notification, audit record and financial decision as applicable.

| **Scenario**                                              | **System response**                                                                                                            |
|-----------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------|
| Flight delayed / early / diverted / missed connection     | Recompute readiness, terminal and driver feasibility; rebook or quote new airport with approval; preserve fare for same route. |
| Immigration / baggage / customs delay                     | Update confirmed or estimated status; hold legal staging or release/reassign; no automatic no-show.                            |
| Driver late / cancels / breakdown / illness               | Risk alert, replacement search, safety-first response, passenger updates; appeal/incident record.                              |
| Both paired legs disrupted / one shared passenger cancels | Replan independently; preserve unaffected commitments and confirmed shared fare.                                               |
| Passenger late, extra bags, extra people or stops         | Check flight deadline/capacity, offer appropriate vehicle or revised terms; no unsafe loading.                                 |
| Merchant out of stock, late or closed; wrong item         | Approved substitution or refund; separate delivery or skip stop; preserve ride.                                                |
| Rental damage, late return, wrong size                    | Document condition; merchant-led resolution; separate collection if needed.                                                    |
| Payment fails / chargeback / payout failure               | Reauthorize or resolve before dispatch; reconcile evidence; retry payout without duplicate debit.                              |
| GPS / app / flight API outage                             | Mark stale, use cached itinerary, SMS/manual status and backup data; conservative scheduling.                                  |
| Accident, harassment, severe weather, airport closure     | Safety escalation; emergency services as appropriate; suspend affected rides; mass replan.                                     |
| No replacement / capacity shortage                        | Notify early; offer approved alternatives, refund and support; log failure and reserve impact.                                 |

## Mass disruption

Use airport-wide incident state, prioritizing safety and departure deadlines. Throttle automated offers, preserve locked fares, reallocate capacity only with accepted driver assignments and notify customers with realistic updates. Operations can pause bookings by airport/zone.

SECTION 10

# Financial settlement & economics

Use a double-entry operational ledger, explicit settlement rules and reconciliation; all figures here are design assumptions.

| **Policy**                    | **Proposed baseline**                                                                                                                               |
|-------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------|
| Commission                    | 15% private/shared; 10% preferred/flash; 12% paired/flex starting rates; v0.4 tests up to 15% by product and floors. Lock disclosed rate per offer. |
| Tips / waiting / cancellation | 100% tips; eligible cancellation fee to driver; approved waiting fee primarily to driver; disclosed reimbursements.                                 |
| Concierge tasks               | Target 90% driver share, 10% platform; quote detour/time, optional acceptance; merchandise billed separately.                                       |
| Partner services              | Contracted referral/merchant fees; disclose sponsored recommendations; no invented affiliate income.                                                |
| Reserve                       | Illustrative \$1 per fulfilled ride for disruption recovery; internal operational reserve, not insurance.                                           |
| Refunds / disputes            | Per-leg and per-order ledger entries; original payment method; approval controls, provider reconciliation.                                          |

## Illustrative \$60 ride economics

| **Component**                                  | **Amount**                        |
|------------------------------------------------|-----------------------------------|
| Passenger base fare                            | \$60.00                           |
| Driver payout (85%)                            | \$51.00                           |
| Platform gross                                 | \$9.00                            |
| Payment / insurance / support / reserve        | \$2.10 / \$3.00 / \$1.00 / \$1.00 |
| Contribution before acquisition/fixed overhead | \$1.90                            |

## Required controls

FIN-01 / P0: authorize at booking or defined pre-dispatch point; handle authorization expiry; capture only eligible charges. FIN-02 / P0: integer minor-unit ledger, unique transaction idempotency keys, daily provider reconciliation, restricted payout changes and audited refund approvals. FIN-03 / P1: report paid/unpaid miles, waiting, net earnings, reserve usage, gross booking value vs platform revenue and margin by ride type.

SECTION 11

# Safety, privacy & compliance

Launch gate: counsel and insurer confirm transportation and delivery operating model, Texas permit and airport authorization \[1–3\].

| **ID / priority** | **Requirement & acceptance condition**                                                                                                                                        |
|-------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| SAFE-01 / P0      | Verify driver eligibility, background/MVR, insurance and vehicle/airport documents; block expired records; driver review and appeal. Configure local rules by airport.        |
| SAFE-02 / P0      | Vehicle plate, driver photo, PIN, masked contact, trip sharing, emergency support, incident record and evidence access. No automatic punitive decisions.                      |
| SAFE-03 / P0      | Wheelchair-accessible request, accessible UI, service animal compliance and required accommodations; consult counsel on accessibility obligations.                            |
| PRIV-01 / P0      | Explicit consent for booking-scoped live location and family sharing; revoke and expire tokens; no immigration records, unrelated passenger addresses or tracking after trip. |
| PRIV-02 / P0      | Least privilege, encryption, segregated driver identity docs, signed access links, configurable retention/deletion, audit and incident-response procedures.                   |
| COMPL-01 / P0     | Airport staging, permitted pickup points and fees; license/insurance including delivery activity; legal review of worker classification, refunds and taxes.                   |
| COMPL-02 / P1     | Allowed-product policy, merchant food handling and cold/hot separation, airline/TSA/destination restrictions, rental liability; refuse hazardous or restricted items.         |
| COMPL-03 / P1     | No stored raw card data; hosted payment flow; consent for communication, calendar and itinerary import; vendor data agreements and privacy notices.                           |

## Release-blocking checks

Approved TNC/partner legal structure, airport operating agreement, insurance covering all active phases and optional tasks, driver screening procedure, accessibility plan, emergency support and financial reconciliation. No pilot with real paying customers until completed.

SECTION 12

# Technical architecture

Recommended implementation: mobile-first, API-driven modular monolith with separate optimization and asynchronous workers. Avoid premature microservices.

## Logical system architecture

| **Layer**                | **Components / responsibility**                                                                                                                  |
|--------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------|
| Experience               | Passenger and driver apps (React Native / Expo with native location modules); guest web; Next.js operations and merchant portals                 |
| Edge / identity          | API Gateway HTTP API, Cognito JWT; role/tenant authorization, rate limits; WAF-capable edge where supported.                                     |
| Domain API               | Python modular domain services on Lambda; FastAPI/container adapter optional later. Booking, pricing, eligibility, tracking, tasks and payments. |
| Decision services        | Python OR-Tools optimizer; fare/rules service; AI orchestration service; validated action gateway                                                |
| Asynchronous work        | Target EventBridge, SQS, Step Functions/Lambda; transactional outbox, dedupe, flight polling, recovery and notifications.                        |
| Data                     | DynamoDB transactional sandbox; Aurora PostgreSQL/PostGIS optional after design gate; S3 documents. No cache as authority.                       |
| Provider adapters        | Maps/traffic, flight data, payments, screening, messaging, delivery, partner rides, calendar and commerce                                        |
| Observability & security | OpenTelemetry, structured logs, dashboards, alerting, secrets manager, encrypted backups, audit store                                            |

## Key architectural decisions

Mobile tracking needs native OS permission testing; use push and authenticated live status/polling. AWS sandbox: API Gateway, Cognito, Lambda and DynamoDB. Target AWS-managed workers and transactional data store; Aurora PostgreSQL/PostGIS only after design and budget gate. Never use a cache as booking authority. See §30.

## Failure isolation

External services use typed adapters, timeouts, rate limits, circuit breakers, webhook signature verification and health metrics. A vendor outage cannot mutate booking commitments or cause duplicate payment. Operations has a manual fallback.

SECTION 12 / CONTINUED

# Architecture & runtime flow

AeroLoop owns the booking, pricing, scheduling, and settlement rules; external services supply data or fulfillment through isolated adapters.

<img src="media/image2.png" style="width:6.85in;height:3.12056in" />

## Example runtime sequence — flight delayed

1\. Flight adapter receives a signed webhook or polls the provider. 2. Worker deduplicates and records the new flight state. 3. Outbox event triggers readiness and scheduling recalculation. 4. Rules and solver identify a feasible reassignment. 5. Domain service checks the current booking version and driver acceptance, then commits atomically. 6. Both apps receive a verified status update; payment rules preserve the confirmed fare. If no feasible driver exists, operations receives an escalation.

## AI action boundary

An AI agent may propose a task or recovery plan through typed tools, but cannot directly write to booking, payment or driver eligibility tables. The domain service validates permissions, business policy, consent and current state before committing changes.

SECTION 13

# Domain model & API contracts

Keep reservation, trip, driver assignment, paired package and concierge order separate to allow independent recovery.

| **Domain entities**                | **Essential attributes / relationships**                                                                    |
|------------------------------------|-------------------------------------------------------------------------------------------------------------|
| Customer, Guest, Consent           | Identity, preferences, role, authorized contacts, scope, expiry; guest token separate.                      |
| Driver, Vehicle, Availability      | Compliance status, vehicle seat/cargo dimensions, driver availability, home zone and constraints.           |
| Booking, TripLeg, Quote            | Customer, route, flight ref, pickup window, deadline, party, price snapshot, policy version, state/version. |
| Assignment, RidePackage, Pool      | Leg↔driver, accepted payout, schedule version; linked legs and consented passenger groups.                  |
| Flight, Airport, PickupZone        | Carrier, number/date, actual/estimated times, terminal, freshness; local timezone, permitted staging.       |
| LocationEvent, ReadinessEvent      | Scoped location/accuracy/time; stage, source, confidence, expiry; limited retention.                        |
| Order, OrderItem, Task, Rental     | Merchant, specification, budget, consent, price, readiness, custody, deadline, fulfillment/return.          |
| Payment, LedgerEntry, Settlement   | Amounts in minor units, currency, external references, status, idempotency, reversal links.                 |
| Incident, RecoveryPlan, AuditEvent | Trigger, risk, proposed actions, human approval, outcomes, correlation ID and history.                      |

## Representative REST / event interfaces

POST /v1/quotes; POST /v1/bookings; POST /v1/bookings/{id}/cancel; POST /v1/offers/{id}/accept; POST /v1/assignments/{id}/status; POST /v1/readiness; POST /v1/tasks; POST /v1/tasks/{id}/approve; GET /v1/drivers/me/earnings; POST /v1/webhooks/{provider}. All mutations require scoped auth and idempotency key; version conflicts return 409.

Events: BookingConfirmed, FlightUpdated, ReadinessChanged, AssignmentCancelled, PickupRiskDetected, TaskReady, PaymentCaptured, RefundIssued, TripCompleted. Envelope: event_id, type, occurred_at_utc, aggregate_id, version, correlation_id, schema_version. Consumers dedupe by event_id; out-of-order versions reconciled against source of truth.

SECTION 14

# Optimization engine & state machines

The solver, not the LLM, determines feasibility and proposes schedules. The rules service validates all state transitions.

## Booking / assignment lifecycle

Booking: REQUESTED → QUOTED → CONFIRMED → IN_PROGRESS → COMPLETED; alternate terminal states CANCELLED / UNFULFILLED. Confirmed bookings may enter RECOVERY_PENDING while retaining the original fare. Assignment: OFFERED → ACCEPTED → EN_ROUTE → STAGED / ARRIVED → ONBOARD → COMPLETE; alternate EXPIRED / RELEASED / CANCELLED. Orders: REQUESTED → APPROVED → RESERVED → READY → COLLECTED → DELIVERED; REFUND / FAILED / RETURNED as appropriate.

## Scheduling algorithm \[4–5\]

Shortlist using indexed corridors/geospatial cells or PostGIS after database selection; route matrix for shortlisted candidates. Use OR-Tools pickup-delivery and time windows over rolling 24–48h; repair locally on events and freeze accepted work except authorized recovery.

| **Constraint / objective** | **Implementation rule**                                                                                                                                                                                                         |
|----------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Hard constraints           | Airport arrival cutoff + conservative travel buffer; legal driver/vehicle, seats/cargo, driver hours/breaks, geofence/staging, agreed windows, consent, no conflicts, pickup before drop, merchant readiness and allowed items. |
| Economic floors            | Driver accepted minimum payout, non-negative incremental contribution or authorized subsidy, max detour, no surprise repricing.                                                                                                 |
| Objective                  | Lexicographic: minimize missed confirmed rides and lateness; then minimize empty miles and wait, maximize driver net hourly income and contribution, preserve schedule stability and fairness.                                  |
| Uncertainty                | Use P90 traffic and readiness ranges calibrated on history; reserve buffer; skip optional task if risk exceeds threshold.                                                                                                       |
| Commit / fallback          | Version-check plan, transactional assignment locks, offer expiry and explicit acceptance. If solver timeout, feasible greedy match or dispatcher review; never apply an infeasible plan.                                        |

## Flash pricing

Apply marginal driver and platform floors in §§22–25. Verify genuine reposition intent and entire package economics; do not sell a hypothetical match. Discounts are bounded, expiring and auditable; no protected-attribute pricing.

SECTION 15

# AI enablement & guardrails

Use AI to understand, predict, recommend and coordinate. Do not allow a language model to invent availability, prices or commitments.

| **AI capability**       | **Inputs → output / control**                                                                                                                            |
|-------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------|
| Concierge agent         | Natural language / itinerary / preferences → typed service request. Ask missing sizes, dates, budget; tool-verified stock and quotes; customer approval. |
| Readiness predictor     | Flight gate time, confirmed stages, historical terminal intervals → readiness range + confidence; manual fallback.                                       |
| Demand forecast         | Historical bookings, flight arrivals, corridor/time, events/weather → demand distribution; backtest by season and zone.                                  |
| Matching advisor        | Candidate plans and cost metrics → explanation/ranking; OR-Tools and rules service own feasible scheduling.                                              |
| Recovery agent          | Flight or assignment events → proposed plan, notifications and alternatives; validated recovery policy / dispatcher escalation.                          |
| Pricing advisor         | Demand, idle capacity and costs → proposed discount; rules enforce bounds, payout and fare lock.                                                         |
| Merchant coordinator    | Task deadline, verified availability, order status → collection/delivery plan; no unapproved purchase or substitution.                                   |
| Support / safety triage | Policy retrieval, status and incident data → draft explanation or escalation; safety emergencies routed to human workflow.                               |

## AI implementation

Amazon Bedrock is selected for AWS AI; use structured tool calls through provider-neutral adapters. Optional LangGraph orchestration; versioned policy retrieval and Python forecasting baselines. Start with rules/quantiles, then evaluate ML. No live model calls in v0.4.

## Mandatory controls

Typed tool schemas; role-scoped tools; no raw payment credentials; retrieved content treated as untrusted; user confirmation for purchases, price changes and new bookings; deterministic policy checks before mutations; human approval for unusual refunds and safety cases; redacted traces, model versioning and replay. AI cannot claim a driver, item or API result is confirmed without authoritative success.

SECTION 16

# Integration catalogue & access strategy

P0 = pilot dependency; P1 = controlled rollout; P2 = expansion. Vendor names are candidates, not signed contracts. Separate APIs from referrals.

| **Domain / candidate**                     | **Mode / release / dependency**                                                                                  |
|--------------------------------------------|------------------------------------------------------------------------------------------------------------------|
| Google Maps Routes / Places; OR-Tools      | P0 API / open-source solver. Route, traffic, location and candidate matching. Confirm usage terms/costs \[4–5\]. |
| FlightAware AeroAPI / Cirium               | P0 primary flight API; P2 secondary. Verify gate times, coverage, polling limits and licensing.                  |
| Stripe Connect / Apple Pay / Google Pay    | P0 hosted payments, onboarding and payouts; merchant-of-record, insurance and risk review.                       |
| Checkr / identity provider                 | P0 screening, MVR and ID; approval, compliance and human review.                                                 |
| Firebase / APNs / Twilio                   | P0 push, SMS, secure communications; consent, deliverability, fallback.                                          |
| Uber third-party rides / Lyft Concierge    | P1 backup ride, only with contract, airport coverage and approved use \[6\].                                     |
| Uber Direct / DoorDash Drive               | P1 delivery fulfillment APIs; business approval, quotes, proof and refund terms \[7–8\].                         |
| Target, H-E-B, local stores / restaurants  | P1 customer prepaid pickup or merchant partnership; authorized collection and verified readiness.                |
| Instacart / Uber Consumer Delivery         | P1 shopping links; P2 authorized embedded commerce where approved \[9–10\].                                      |
| Google / Apple Calendar; Gmail/Outlook     | P1 calendar; P2 scoped itinerary import; consent, forwarding alternative.                                        |
| Mappedin / airport maps / weather          | P1 official maps/weather; P2 licensed indoor mapping; verify airport data and coverage.                          |
| Gift, rental, hotel, event, eSIM providers | P2 referrals or direct contracts: Zola, BabyQuip, ClubHub, Ski Butlers, Scootaround, Airalo, Viator.             |
| Accounting / EV / mileage / tolls          | P2 export or approved partner interfaces; no unauthorized access to competitor driver apps.                      |

Integration adapter contract: quote → reserve → confirm → status → cancel/refund (where supported). Record provider reference, expiry, SLA, terms and idempotency. Do not model referral links as transactional API integrations.

SECTION 17

# Non-functional requirements & test plan

Proposed engineering targets for pilot; measure under representative load and real operating conditions before scaling.

| **NFR**                 | **Target / verification**                                                                                                                          |
|-------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------|
| Availability            | 99.9% monthly core booking API target; monitor vendor-dependent failures separately; incident runbooks.                                            |
| Latency                 | p95 internal read \<500 ms; p95 quote \<5 s when provider healthy; solver budget 15 s for local repair, fallback on timeout.                       |
| Tracking                | Target 5–15 s driver updates when actively en route, adapt battery/network; show stale after 60 s or configured threshold.                         |
| Recovery                | RPO ≤15 min; RTO ≤60 min for core platform; backups and restore rehearsal; manual dispatch fallback.                                               |
| Security                | TLS, encrypted at rest, RBAC, MFA for privileged roles, webhook validation, OWASP testing, dependency and secret scanning.                         |
| Accessibility           | WCAG 2.2 AA target for web, native screen-reader/large-text testing; keyboard and accessible guest flows.                                          |
| Audit and observability | Correlation IDs, structured events, metrics for queue lag, payment mismatch, missing location, booking risk; retention policy reviewed by counsel. |

## Critical acceptance tests

1\. Concurrent driver acceptance: only one winner; no double assignment. 2. Two-way cancellation: unaffected booking and fare retained. 3. Flight delayed 3h: driver released/reassigned; no fee. 4. TagAlong cancellation: price locked. 5. GPS denied: manual/SMS flow works. 6. Gloves unavailable: no unapproved purchase; ride remains. 7. Food pickup threatens cutoff: separate delivery or skip. 8. Duplicate payment webhook: one ledger posting. 9. Driver document expiry: blocked. 10. Partner/API outage: clear stale status, manual fallback. 11. Unauthorized tracking: access denied. 12. Mass cancellations: bounded reserve and prioritized recovery.

## AI evaluation

Replay labeled scenarios; score intent/slot accuracy, grounded quote correctness, unsafe-action rate (target zero), tool success, ETA calibration, forecast error, human escalation, hallucination and privacy leakage. Shadow-run solver against dispatcher baseline; gate release on safety and feasible plans.

SECTION 18

# Implementation roadmap & decisions

Sequence by operational risk and evidence; not committed dates or delivery estimates.

| **Stage**               | **Deliverables / exit criteria**                                                                                                                                                  |
|-------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| 0 — Validate            | Driver and traveler interviews; sample actual fares/empty miles; airport/insurance/legal review; vendor sandbox trials; agreed policies and target economics.                     |
| 1 — Controlled MVP      | Guest/passenger and driver apps, P0 booking, paired matching, payments, flight/readiness, dispatch and recovery. Synthetic scenarios pass; no paid live service before approvals. |
| 2 — Pilot IAH corridor  | Approved drivers, monitored bookings, backup partners, manual oversight; measure fulfillment, paid-mile ratio, driver net/hour, savings and contribution.                         |
| 3 — Savings & concierge | TagAlong, flash deals, prepaid meal/gift/glove/grocery collection, event links; validate food safety, detour and incremental economics.                                           |
| 4 — Connected platform  | Merchant portal, authorized APIs, rental returns, partner ride backup, AI concierge, demand prediction and multi-airport expansion.                                               |

## Open decisions and risks

Confirm brand, operating entity, permit model, insurance, actual airport fees, screening, accessibility, rates, API fees, location retention, acquisition, merchant liability and demand density. AWS development budget selected: \$100/month; new account and private GitHub pending. Assign owners before launch.

## Deliverables for engineering kickoff

Prioritized backlog from requirement IDs; UX wireframes and role matrix; OpenAPI and event schemas; database migrations; policy configuration; solver simulation with anonymized demand; threat model; integration sandbox tests; CI/CD and observability; pilot operations handbook.

## Source notes

Version 2.0 preserves the v1.0 requirements and expands them from later discussions, v0.4 code and local tests. Targets and modeled fares are not commercial quotations or proven performance. Vendor and regulatory terms require validation.

SECTION 19

# Reference register

Baseline source register from v1.0, dated December 11, 2026. Selected Texas/Houston and AWS sources rechecked in this revision; confirm applicable terms directly before launch.

**\[1\] Texas TDLR — permit application**

https://www.tdlr.texas.gov/tnc/apply.htm

**\[2\] Texas TDLR — operations and compliance**

https://www.tdlr.texas.gov/tnc/operations.htm

**\[3\] Houston Airports — commercial vehicle permits**

https://www.fly2houston.com/airport-business/resources/commercial-vehicle-permits/

**\[4\] Google OR-Tools — pickups and deliveries**

https://developers.google.com/optimization/routing/pickup_delivery

**\[5\] Google OR-Tools — time windows**

https://developers.google.com/optimization/routing/vrptw

**\[6\] Uber — third-party rides**

https://developer.uber.com/docs/third-party-rides-demand-v1/introduction

**\[7\] Uber Direct — delivery overview**

https://developer.uber.com/docs/deliveries/overview

**\[8\] DoorDash Drive — integration requirements**

https://developer.doordash.com/en-US/docs/drive/overview/integration_requirements/

**\[9\] Instacart — developer platform**

https://docs.instacart.com/developer_platform_api/

**\[10\] Uber — consumer delivery APIs**

https://developer.uber.com/docs/consumer-delivery/introduction

## Additional validation resources (not independently rechecked for this specification)

TSA food rules: https://www.tsa.gov/travel/security-screening/whatcanibring/food

Stripe Connect: https://stripe.com/connect \| FlightAware: https://www.flightaware.com/commercial/data \| Checkr: https://checkr.com/our-technology/background-check-api

SECTION 20

# Completeness audit & revision map

This revision is the controlling specification. Original requirement IDs remain stable. The following audit maps the subsequent discussions to detailed requirements and release gates.

| **Area**                    | **Revision coverage**                                                                          |
|-----------------------------|------------------------------------------------------------------------------------------------|
| Passenger and driver        | §§2–4 retained; §§24–29 add intent, driver decisions, eligibility, convenience and scenarios.  |
| Pricing                     | §§21–23: class, distance, time, seats, stops, peak, thresholds, actual local engine outputs.   |
| Return journey intelligence | §§24–25: full/partial, waiting, passenger interest, targeted discounts, time value and energy. |
| Finance & exceptions        | §§26,28: payout, cancellation, refund, reserve, no-show and cascading failures.                |
| Driver standards            | §27: age, screening, vehicle classes, cargo, cleanliness, training and approvals.              |
| Concierge                   | §29: gloves, meals, gifts, rentals, travel-purpose and group services.                         |
| AWS / AI / partners         | §§30–32: actual sandbox, target architecture, cost, data, API, AI, integrations.               |
| Verification                | §§33–34: scenario tests, gap register, launch gates and references.                            |

## Decision and evidence register

Agreed: airport-exclusive transportation with journey-linked services; AWS; new private GitHub; \$100/month AWS development budget. Houston pilot, rates, vehicle limits, cancellation policy and KPIs remain proposed. The original 21-page document is retained and amended, not discarded.

Reviewed v0.4 backend, pricing, eligibility, return optimizer, SAM template, tests and release notes. Re-executed local unit suite: 77 tests passed. No AWS deployment, real merchant/flight/payment transactions or commercial testing. No code changes in this document revision.

SECTION 21

# Versioned pricing policy & rate card

PRICE-01 / P0. Server-side integer-cent pricing using actual road distance and predicted driving time in production. Sandbox inputs are synthetic. Never accept a client-submitted fare.

| **Class** | **Base** | **Per mi** | **Per min** | **Min.\*** | **Cost/mi** | **Seats** |
|-----------|----------|------------|-------------|------------|-------------|-----------|
| Economy   | \$5      | \$1.15     | \$0.35      | \$24       | \$0.40      | 4         |
| Comfort   | \$6.50   | \$1.35     | \$0.42      | \$29       | \$0.48      | 4         |
| XL        | \$8.50   | \$1.55     | \$0.48      | \$35       | \$0.58      | 6         |
| SUV       | \$10     | \$1.75     | \$0.55      | \$40       | \$0.65      | 6         |
| Premium   | \$15     | \$2.25     | \$0.75      | \$55       | \$0.85      | 4         |

\* Minimum metered fare before economic floors. Cost/mile is a modeled operating allowance, not reimbursement or tax rate. Accessible service requires approved policy and vehicle; no disability surcharge.

| **Rule**      | **Current model / production requirement**                                                                                                    |
|---------------|-----------------------------------------------------------------------------------------------------------------------------------------------|
| Time bands    | Weekdays 06:00–09:00, 16:00–19:00 CT; overnight 23:00–05:00 daily: +8%. Use local pickup timezone; DST-safe UTC storage.                      |
| Demand        | 0–12% extra; combined cap 20%. Demand not enabled in booking API. Transparent, non-discriminatory rates.                                      |
| Stops         | Each \$2 + routed detour distance/time + \$0.50/min wait. Sandbox 2 mi and 5 driving min/stop; max five stops, 60 min/stop and 180 min total. |
| Seats / cargo | Private fare per vehicle, not per seat. Shared per party; actual occupied seats, luggage dimensions, child seats and accessible fit.          |
| External fees | IAH \$3 / HOU \$2.75 placeholders; not official. Actual fees by direction, airport, agreement and date. Tolls/taxes separate.                 |
| Quote lock    | 10-minute TTL or earlier pickup; owner scoped, one booking ID, version and breakdown. No silent repricing after confirmation.                 |

PRICE-02 / P0. Rate changes require audited version, effective date and rollback. Keep existing quote snapshots. Benchmark like-for-like actual Houston fares before launch.

SECTION 22

# Fare formulas & profitability floors

PRICE-03 / P0. Optimize customer price subject to driver and platform economics. Decline or rematch an uneconomic ride rather than hiding a loss.

## Deterministic calculation (USD; enforce integer cents)

Metered M = max(class minimum, base + loaded miles × mileage rate + drive minutes × time rate). Uplift U = M × min(20%, peak + demand). Stops S = \$2 × stops + \$0.50 × wait minutes. Target T = M + U + S − M × eligible discount. Detour miles/time already included in M; do not charge twice.

Vehicle cost D = all physical miles including pickup/reposition × class cost per mile. Work hours H include driving, empty travel, waiting and staging (15 min sandbox). Payout = transport × (1 − commission c). Driver floor Fd = (D + minimum net hourly × H)/(1 − c). Sandbox minimum net target \$20/hr before tax; driver may set higher preference.

External fee E = tolls + airport fees. Processing = 2.9% × (transport + E) + \$0.30 per party. Contribution = commission − processing − \$4 per party. Minimum \$1 contribution per party: Fp = (5.30 × party count + 0.029 × E)/(c − 0.029). This assumes c \> 2.9%; taxes and actual provider charges require separate reconciliation.

Final transport = max(T, Fd, Fp), rounded conservatively and validated in cents. Customer total = transport + E + tax. Search approved commission steps up to 15% for lowest sustainable fare; prefer lower rate at equal price. Display actual rate and payout.

| **Product**         | **Nominal discount**     | **Starting commission** |
|---------------------|--------------------------|-------------------------|
| Private / preferred | 0%                       | 15% / 10%               |
| Flexible            | 15%                      | 12%                     |
| Paired              | 20%                      | 12%                     |
| Flash               | 35% max                  | 10%                     |
| TagAlong            | 20% vehicle-level target | 15%                     |

PRICE-04 / P1. Only sell a discount when verified inventory exists and final price is lower than comparable private fare. Floors may reduce savings. Fund any explicit promotional subsidy separately; no hidden driver payout reduction.

SECTION 23

# Worked fares: Katy & Galveston

Actual v0.4 sandbox outputs rerun for Monday December 14, 2026 at 10 AM CT, economy, 2 passengers, 2 bags, no stops/tolls/tax. Modeled airport fee \$3.

| **Component**             | **Katy → IAH**       | **Galveston → IAH**     |
|---------------------------|----------------------|-------------------------|
| Distance / drive time     | 45 mi / 60 min       | 71 mi / 90 min          |
| Base + distance + time    | \$5 + \$51.75 + \$21 | \$5 + \$81.65 + \$31.50 |
| Transport / total         | \$77.75 / \$80.75    | \$118.15 / \$121.15     |
| Commission / payout       | \$11.66 / \$66.09    | \$17.72 / \$100.43      |
| Empty miles / work time   | 27 / 111 min         | 42.6 / 159 min          |
| Vehicle cost / net        | \$28.80 / \$37.29    | \$45.44 / \$54.99       |
| Net/hour                  | \$20.15              | \$20.75                 |
| Processing / contribution | \$2.65 / \$5.01      | \$3.82 / \$9.90         |

| **Scenario**       | **Katy total / payout / net/hr**      | **Galveston total / payout / net/hr**  |
|--------------------|---------------------------------------|----------------------------------------|
| Flexible           | \$69.14 / \$58.20 / \$20.00           | \$103.43 / \$88.38 / \$20.68           |
| Paired             | \$65.20 / \$54.74 / \$24.30           | \$97.52 / \$83.18 / \$25.46            |
| Flash              | \$55.24 / \$44.93 / \$20.00           | \$79.80 / \$69.12 / \$21.42            |
| Shared (2 parties) | \$47.53 + \$47.52 / \$75.69 / \$22.10 | \$64.17 + \$64.16 / \$103.98 / \$20.00 |

## Peak + stop

Katy 07:00 CT, one stop, 15 min wait: 47 loaded mi, 65 driving min; \$5 + \$54.05 + \$22.75 = \$81.80; +\$6.54 peak +\$9.50 stop/wait +\$3 airport = \$100.84. Driver \$83.16; cost \$29.60; 131 work min; net \$24.53/hr; contribution \$7.45.

Conditional scenarios are not bookable. Private assumes 60% empty miles/time, flexible 40%, pair 15%, flash 5%; pooled two equal parties and two fee allocations. Production must use actual route inventory, fees and costs.

SECTION 24

# Return journey decision engine

RET-01 / P0. Driver declares intended destination, latest arrival, maximum waiting/detour, minimum incremental benefit, value of time, vehicle, next commitments and task preferences.

| **Option**          | **Feasibility and decision logic**                                                                                                                      |
|---------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------|
| Leave empty         | Baseline actual route, duration, vehicle cost, energy and arrival; no fictional lost fare.                                                              |
| Full return         | Airport rider toward driver destination; check readiness, staging, detour and delay buffer.                                                             |
| Partial return      | Airport passenger to intermediate point (e.g. League City). Compute paid and empty remainder, actual geometry and next trip reachability.               |
| Wait                | Assigned: honor commitment or recover. Available request: reserve before calling confirmed. Interest/prediction: probability, bounded wait and recheck. |
| Multi-segment       | Chain eligible airport-linked trips and optional tasks, not general non-airport rideshare.                                                              |
| Reposition / charge | Compare legal staging or EV charge with leave now. No curb idling or unsafe wait.                                                                       |

## Optimization objective

For each feasible plan i: net_i = payout_i − all physical operating costs_i; value_i = net_i − driver time value × work hours_i. Incremental value = value_i − value_leave. Show absolute net/hour as well as incremental benefit. Prioritize deadlines, legal staging, breaks, vehicle/cargo, consent, next pickup travel and home arrival limit over profit.

RET-02 / P1. Expected value for an uncertain booking = probability × (incremental payout − extra costs on success) − additional time cost − expected failed-search cost − opportunity cost of foregone alternatives. Include cancellation risk. Reassess every 10 min and on material events; bound wait by driver consent and latest departure. Sparse data → no numerical forecast claim.

RET-03 / P1. Driver sees pickup, drop-off, payout, total time, paid/empty miles, net/hour, time to home, certainty, expiry and reason. Accept explicitly. Advisory never auto-dispatches.

SECTION 25

# Return economics & targeted discounts

Illustrative IAH → Galveston corridor: 71 mi/90 min; cost \$0.40/mi; driver time value \$20/hr. No detours. Paid ride options include buffer.

| **Measure**         | **Empty**  | **Partial (League City)** | **Full (Galveston)** |
|---------------------|------------|---------------------------|----------------------|
| Wait / total time   | 0 / 90 min | 15 / 125 min              | 60 / 170 min         |
| Paid / empty miles  | 0 / 71     | 49 / 22                   | 71 / 0               |
| Payout              | \$0        | \$45                      | \$80                 |
| Vehicle costs       | \$28.40    | \$28.40                   | \$28.40              |
| Net                 | −\$28.40   | \$16.60                   | \$51.60              |
| Net/hour            | −\$18.93   | \$7.97                    | \$18.21              |
| Extra time          | 0          | 35 min                    | 80 min               |
| Incremental value\* | \$0        | \$33.33                   | \$53.33              |

\* After valuing extra time. Start 10 AM; arrive home 11:30 AM, 12:05 PM, 12:50 PM. Full wins on value, but a 12:15 deadline makes partial preferable. Same physical mileage: earning on empty miles does not necessarily reduce driver mileage.

## RET-04 / P1 — Interest and offer lifecycle

Interest: opt-in route, window, budget, party/cargo, sharing, notification preferences and expiry. BROWSING (aggregate) → INTERESTED → OFFERED → HELD → CONFIRMED, or EXPIRED/DECLINED. A request is not an assigned booking. Progressive discounts as departure approaches; notify eligible interested travelers only, suppress repeated alerts, withdraw stale offers.

Actual discount preview: \$121.15 reference → \$79.80 (\$76.80 transport + \$3 fee); driver \$69.12; commission \$7.68; processing \$2.62; \$4 allowance; contribution \$1.06; savings \$41.35. Marginal inputs: zero extra mi, 60 extra min. Verify entire itinerary and genuine intent; reserve capacity atomically and lock fare/payout before confirmation.

Waiting example: 70% chance of \$75 payout less \$5 extra cost; 60 min at \$25/hr. Expected value \$49 − \$25 = \$24 before other costs; break-even probability 35.7%. Compare against confirmed partial ride, not merely empty return. No waiting recommendation after cutoff.

SECTION 26

# Package economics, settlement & reserves

FIN-04 / P0. Model entire continuous package, not two disconnected ride estimates. Allocate common miles once, retain per-leg fare and payout independently.

| **Galveston cycle**     | **Unpaired**      | **Paired (example)**          |
|-------------------------|-------------------|-------------------------------|
| Customer fares          | \$121.15          | \$121.15 + \$97.52 = \$218.67 |
| Driver payout           | \$100.43          | \$100.43 + \$83.18 = \$183.61 |
| All physical miles      | 152               | 152                           |
| Vehicle cost            | \$60.80           | \$60.80                       |
| Work time               | 3h 15m            | 3h 45m                        |
| Net / net hourly        | \$39.63 / \$12.19 | \$122.81 / \$32.75            |
| Platform contribution\* | \$9.90            | \$14.11                       |

\* Sum of standalone sandbox contribution estimates; not a real package quote. Continuous route differs from standalone modeled deadhead; unpaired cycle misses \$20/hour floor, so production should reprice or rematch before booking.

## Settlement and disruption cost

FIN-05 / P0. Transport, merchandise, tasks, tolls, tax, discounts, tips, refunds, driver payable and platform revenue separated. Stripe Connect sandbox first; authorize/capture/refund/reconcile/settle idempotently. Tips 100%, eligible cancellation fee 100% net of rebate; approved waiting payout and reimbursement disclosed. No raw card storage.

FIN-06 / P0. Current \$4 modeled insurance/support/reserve allowance is unvalidated. \$60 transport, no pass-through: \$51 payout, \$9 commission, \$2.04 processing, \$4 allowance = \$2.96 contribution. Legacy §10 uses \$5 allowance and \$2.10 illustrative processing; do not combine models.

500 bookings/day × 30 × \$50 × 15% = \$112,500 monthly gross commission. At actual contribution \$1.50/booking: \$22,500 before fixed costs. \$1 reserve/ride = \$15,000; 5% incidents × \$15 = \$11,250 expected costs; \$3,750 surplus before tail events. Stress correlated cancellations and backup cost. Internal reserve is not insurance.

SECTION 27

# Driver eligibility, vehicle standards & quality

DRV-09 / P0. Mandatory legal eligibility and platform quality gates are separate from ratings and pricing. Verify legal rules and insurer conditions before launch; Texas minimum driver age 18, AeroLoop proposed minimum 21.

| **Class** | **Max age\*** | **Min seats/bags\*** | **Sandbox quote caps** |
|-----------|---------------|----------------------|------------------------|
| Economy   | 12 yr         | 4 / 3                | 4 / 4                  |
| Comfort   | 8 yr          | 4 / 4                | 4 / 5                  |
| XL        | 12 yr         | 6 / 4                | 6 / 6                  |
| SUV       | 10 yr         | 6 / 6                | 6 / 8                  |
| Premium   | 6 yr          | 4 / 3                | 4 / 4                  |

\* Proposed standards. Actual approved class/model, occupied-seat cargo fit and dimensions override quote caps; XL/SUV full seats reduce modeled bag capacity by one. Four doors and applicable legal seating limit; accessible vehicle approval separate.

| **ID / priority** | **Requirement and acceptance**                                                                                                                                                                                                                                    |
|-------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| DRV-10 / P0       | Identity/license, background and driving record screening, renewals, registration, insurance, authorized use, airport permissions and training. Block expired/missing or safety hold.                                                                             |
| DRV-11 / P0       | Tires, brakes, lights, airbags, belts, AC, doors, windshield, title and recall checks; annual platform inspection proposed. Verify EV range, cargo and restraints.                                                                                                |
| DRV-12 / P0       | Daily clean interior/exterior, no odor/smoke/stains/hazards; clear cargo. Photo and attestation; recheck after incident. Human review; AI cannot prove smell/mechanical safety.                                                                                   |
| DRV-13 / P0       | Submit → verify → human approve → active; suspend/expire/reject with reason and appeal. Validate through trip end + buffer, recheck at dispatch, atomic profile version.                                                                                          |
| DRV-14 / P1       | Optional airport, family, food, concierge, accessibility, premium, EV and group training. Reliability weights: punctuality 25%, completion 20%, cleanliness 20%, service 15%, communication 10%, extras 10%; excuse verified disruptions; fair new-driver review. |

Example: 4 passengers + 6 bags cannot fit a verified sedan with 3 occupied-seat bags. Offer measured XL/SUV or alternative; expired insurance blocks regardless of price.

SECTION 28

# Disruption rules & cancellation scenarios

EXC-01 / P0. Proposed fees on locked transport subtotal. Use exact seconds relative to latest communicated pickup. Preserve original fares and independent booking commitments.

| **Trigger**                                                         | **Example: \$60 transport**                                                                    |
|---------------------------------------------------------------------|------------------------------------------------------------------------------------------------|
| More than 60 min before                                             | Free; refund \$60, release schedule.                                                           |
| \>30 to ≤60 min                                                     | 25% = \$15; refund \$45. Exactly 60 min included.                                              |
| 0 to ≤30 min                                                        | 50% = \$30; refund \$30, unless arrival/no-show rule applies.                                  |
| After pickup + verified arrival/no-show                             | 75% = \$45; refund \$15. No fee for early driver arrival. No-show requires grace and evidence. |
| No driver / platform or driver fault / verified flight cancellation | No fee; full unconsumed ride refund; eligible capped driver reimbursement from reserve.        |
| Comparable replacement                                              | 50% fee rebate after qualifying replacement; \$15 fee becomes \$7.50, driver receives \$7.50.  |
| Trip already started                                                | Disclosed completed/early termination policy, no double charge; final policy to approve.       |

## SYNC-05 / P0 — Two-way passenger and driver readiness

International stages: gate, deplane, immigration, baggage, customs, walking to pickup, ready. Domestic skips border stages. Passenger confirms or app estimates with timestamp/confidence; driver sees stage only, no immigration records. Passenger sees driver en route/staged/approaching/arrived; prior ride only availability ETA. Scoped tracking, consent, SMS/offline fallback.

Flight delayed 2h: update readiness, release conflicting driver, backup without repricing. Driver cancels within hour: urgent rematch, approved carrier, notify/refund if unfulfilled. One paired leg cancels: keep other leg and publish verified offer; pooled partner cancels: preserve other fare.

Home grace 15 min; domestic 45 and international 90 min from gate subject to agreed ready time; shared 10 min. \$0.50/min optional approved waiting; legal staging only. No no-show based solely on stale GPS. Exact enforcement and compensation limits require approval.

SECTION 29

# Traveler needs & concierge economics

COM-09 / P1. Each departure asks “Need anything before you leave?” Arrival asks “Need anything when you arrive?” Optional purpose, itinerary and weather recommendations; no autonomous purchases.

| **Traveler**              | **Examples and fulfillment**                                                                                   |
|---------------------------|----------------------------------------------------------------------------------------------------------------|
| Winter, sports, adventure | Gloves, chargers, ski/golf/cricket equipment, sunscreen, destination rental; prepaid pickup or hotel delivery. |
| Wedding / celebration     | Gift registry, flowers, formalwear, cake, tailoring, guest links, gift wrapping.                               |
| Family / senior           | Child seats, stroller, mobility aid, luggage help; qualified provider and accessible vehicle.                  |
| Business / student        | Printing, workspace, suit, dorm kit, adapters, eSIM, corporate receipts.                                       |
| Returning / cruise        | Dinner, milk, groceries, pets, port transfer, luggage storage, cruise times.                                   |

## Three cost examples

Colorado family: \$45 ride + adult gloves \$40 + child gloves \$15 + sandwiches \$24 + collection \$15 = \$139 before tax. Merchant products \$79 separate. Driver at 85% ride and 90% task share gets \$38.25 + \$13.50 = \$51.75; gross platform \$8.25 before costs. Approve size, budget, substitutions and item availability; no driver personal cash.

Meal only: four airport meals assumed \$20 = \$80 vs four \$9 local meals + \$6 collection = \$42; save \$38. If also \$9 shopping fee, total \$51, combined savings \$29. Merchant allergen info, portable food, safe temperatures, TSA liquid/solid and destination rules; do not guarantee security approval.

Rental: airline baggage \$70 + larger vehicle \$25 = \$95; four days × \$15 + \$15 collection/return = \$75, saving \$20. Verify deposit, fit, condition, return and liability. If order jeopardizes flight deadline, skip or approved delivery independently. Refund/return merchandise per disclosed terms, not ride cancellation policy.

SECTION 30

# AWS-native architecture & cost plan

ARCH-01 / P0. us-east-1 proposed; dedicated AWS account, private aeroloop GitHub, approved \$100/month development budget. Minimal current SAM stack vs phased target.

| **Layer**     | **Current v0.4**                            | **Target / gate**                                                                               |
|---------------|---------------------------------------------|-------------------------------------------------------------------------------------------------|
| Apps / edge   | Local HTML/Python HTTP                      | React Native/Expo apps, Next.js admin/merchant; Amplify or S3/CloudFront; Route 53.             |
| Auth / API    | Cognito admin-only test users; HTTP API JWT | Guest links, onboarding, admin MFA, RBAC, typed APIs and throttling.                            |
| Compute       | Lambda 3.12, 256 MB, 10s, concurrency 5     | Domain Lambda modules, SQS, EventBridge, Step Functions; Fargate batch solver if needed.        |
| Data          | DynamoDB on-demand, TTL, SSE, PITR          | Transactional repository, GSI/geo shortlist, private S3 docs. Aurora/PostGIS after budget gate. |
| AI / partners | No live integrations                        | Bedrock tool gateway, Secrets Manager/KMS, adapter circuit breakers, outbox.                    |
| Ops / CI      | SAM, GitHub CI, 14-day logs                 | Dev/stage/prod separation, GitHub OIDC, alarms, tracing, rollback and restore.                  |

## Budget allocation (not an AWS quotation)

| **Service**        | **Monthly** | **Service**         | **Monthly** |
|--------------------|-------------|---------------------|-------------|
| API/Lambda         | \$10        | Auth                | \$5         |
| Data/storage       | \$15        | Bedrock experiments | \$25        |
| Logging/monitoring | \$10        | Events/messages     | \$5         |
| Web hosting        | \$10        | Contingency         | \$20        |
| Total              | \$100       | External APIs       | Separate    |

ARCH-02 / P0. Alerts 50/80/100% actual and 100% forecast; not a hard cap. Limit requests, concurrency, token usage, log retention and vendor calls; review billing and disable optional features. Avoid NAT gateways, always-on containers and provisioned DB until justified. SAM validation/cloud smoke/repository creation pending.

SECTION 31

# Data, APIs & safe transactions

ARCH-03 / P0. Separate booking, assignment, quote, package, intent, interest and merchant order. Store policy versions, UTC + local timezone, currency/minor units, idempotency and optimistic revision.

| **Entity**                  | **Required fields / invariants**                                                                                            |
|-----------------------------|-----------------------------------------------------------------------------------------------------------------------------|
| ReturnIntent                | Driver/vehicle, airport, destination, ready/latest times, max wait/detour, minimum value, opt-in, status/version/expiry.    |
| PassengerInterest           | Customer scope, route/window, budget, party/cargo, sharing, consent, expiry; not a booking.                                 |
| Opportunity / OfferHold     | Source request or interest, verified itinerary, certainty, forecast, quote/payout, hold/version/TTL, economics; one winner. |
| DriverProfile / Inspection  | Verified attributes, expiry, safety hold, classes/airport, occupied-seat cargo, protected evidence and review.              |
| FarePolicy / QuoteSnapshot  | Rate version, route/source/time, class, inputs/floors, fees, discounts, commission, owner, expiry.                          |
| JourneyPlan / LegCost       | Ordered segments, miles, minutes, wait, energy, baseline and incremental costs; committed legs protected.                   |
| Settlement / Reserve / Task | Independent ride and order ledgers; consent, payout, refund, evidence, event dedupe.                                        |

## Interface mapping

Implemented: POST /pricing/quote, /pricing/scenarios, /bookings, /packages/accept, /driver/return-plan; GET /bookings and /bookings/{id}/matches; POST /bookings/{id}/accept or /cancel. Proposed /v1/return-intents, /v1/interests, /v1/opportunities, /v1/offers/{id}/hold and /accept, /v1/driver/inspection, /v1/dispatch/validate. Scope/auth + idempotency; 409 on stale version.

Events: ReturnIntentPublished, InterestRegistered, OfferHeld/Expired, BookingConfirmed, FlightUpdated, EligibilityChanged, DriverReady, PickupRiskDetected, TaskReady, SettlementPosted. Transactional outbox, dedupe, signed webhook, conditional writes. Enforce expiry synchronously; TTL cleanup asynchronous. Do not reserve from stale advisory.

SECTION 32

# AI, forecasting & partner integrations

AI-01 / P0. Deterministic rules/solver own pricing, safety, scheduling and transactions. Amazon Bedrock assists interpretation, prediction and explanation through constrained tools.

| **Capability**       | **Design and fallback**                                                                                                                                                      |
|----------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Demand / return      | Historical zone/time, flight/cruise schedule, intent conversions, weather. Empirical quantiles first; calibrated booking probability; sparse data → no numerical prediction. |
| Matching / pricing   | OR-Tools or bounded search; score incremental net, physical mileage, wait, risk. AI explains, cannot invent routes or fares.                                                 |
| Concierge            | Extract item/size/budget/date; tools verify inventory, route and price; approval before purchase. Referral/manual if no API.                                                 |
| Readiness / recovery | Flight + confirmed stages + historical intervals; uncertainty/freshness; stale → ask or dispatch manually.                                                                   |
| Driver quality       | Vision flags visible clutter/damage for human review, not odors/mechanics or protected traits.                                                                               |
| Evaluation           | Replay, calibration/Brier score, forecast error, grounded tool success, unsafe actions zero target, privacy/injection testing and rollback.                                  |

## Integration expansion

Maps/Places/routes; FlightAware/Cirium; port schedule with licensing; weather; Stripe Connect/Identity; Checkr/MVR; NHTSA VIN/recall; APNs/FCM/Twilio; official maps. Backup licensed carriers/Uber/Lyft approved interfaces only. Uber Direct/DoorDash Drive fulfillment, not unrestricted consumer ordering. Instacart lists, Target/H-E-B prepaid pickup, merchant/gift/rental/hotel/eSIM/event links until agreements. No unauthorized scraping or competitor driver data access.

AI-02 / P0. Tool evidence, correlation ID, role scope, redacted traces, rate/token cap, model version, confidence and human escalation. Untrusted merchant text cannot instruct tools. No live Bedrock or partner integrations configured.

SECTION 33

# Acceptance scenarios & pilot measurement

Supplement §17. Each test must validate invariants, failure handling and evidence, not only success responses.

| **Test ID / scenario**    | **Acceptance**                                                                                                                      |
|---------------------------|-------------------------------------------------------------------------------------------------------------------------------------|
| T-01 Pricing              | Reproduce §23 cents, peak/timezone/floors; stale, tampered or unauthorized quote rejected.                                          |
| T-02 Concurrent hold/pair | Only one winner; both legs reserve or neither; failed payment releases hold; idempotent retry.                                      |
| T-03 Driver gate          | Expired insurance, stale inspection, cargo mismatch, unsafe vehicle block; atomic acceptance and dispatch recheck.                  |
| T-04 Return deadline      | 12:50 full fails 12:15 deadline; 12:05 partial viable; no wait if expected value below next alternative. Assigned work protected.   |
| T-05 Targeted offer       | Interest not assignment; stale intent/expired hold invalid; floors; confirmed fare and payout unchanged.                            |
| T-06 Disruptions          | Flight delayed 3h, diversion, T−45 cancel, no-show, driver breakdown, pooled cancellation; independent recovery and correct refund. |
| T-07 Concierge            | Gloves unavailable, food late, cargo overloaded, rental damaged, ride cancel after order; no unapproved purchase or unsafe detour.  |
| T-08 System faults        | Duplicate webhook, out-of-order event, GPS/API outage, offline app, payout fail; no duplicate ledger or leaked location.            |
| T-09 Scale/safety         | Mass cancellations, severe weather, consent revocation, abuse, restore/load test; human escalation.                                 |

## Simulation and KPIs

Simulate 100 drivers, 1,000 daily requests, 90 days; variable cancellations/delays/conversion. Compare same demand against nearest-driver/no-pairing baseline. Targets fulfillment ≥99%, on-time ≥98%, paired rate ≥60%, deadhead −30%, net/hour +25%, savings ≥20% comparable flexible rides; positive contribution. Measure full/partial match, wait calibration, energy, idling and actual network vehicle miles including detours. Paid miles do not equal avoided emissions.

SECTION 34

# Implementation gap register & launch gates

v0.4 local audit: 77 passing automated tests, December 11, 2026. Not cloud verification or commercial readiness. No source-code modifications in this revision.

| **Workstream**  | **Observed status / next gate**                                                                                                                    |
|-----------------|----------------------------------------------------------------------------------------------------------------------------------------------------|
| Booking/pricing | Local atomic accept/package/quotes tested. Live addresses, actual route costs, ledger, dispatch validation and cloud concurrency pending.          |
| Eligibility     | Strict evaluator optional; synthetic mode default. Admin approval, screening, real documents, recheck, accessible and multi-vehicle flows pending. |
| Return          | Read-only single modeled IAH corridor, full/partial, discount preview. No actual offer hold, forecast, notifications, multi-hop or live geometry.  |
| Applications    | Local web only; native apps, GPS, flight readiness, guest/family, merchant portal pending.                                                         |
| AWS/GitHub/AI   | SAM/CI prepared; deployment not verified; account and repository pending. Bedrock and provider adapters not live.                                  |
| Commercial      | License/airport agreement, insurance, accessibility, actual rates, driver supply, backup, support, privacy and pilot economics are release gates.  |

## Additional sources and evidence

Texas TDLR: https://www.tdlr.texas.gov/tnc/drivers.htm  
Texas statute: https://tcss.legis.texas.gov/resources/OC/htm/OC.2402.htm  
Houston Airports: https://www.fly2houston.com/airport-business/resources/commercial-vehicle-permits/  
AWS decision guide: https://docs.aws.amazon.com/decision-guides/latest/decision-guides/choosing-aws-serverless-service.html

Engineering: AeroLoop_AWS_v0.4.zip; backend/pricing.py, eligibility.py, return_optimizer.py, schedule.py, app.py; template.yaml; docs/PRICING_AND_ELIGIBILITY.md, RETURN_OPTIMIZATION.md, RELEASE_STATUS.md; unittest discovery. Earlier §19 sources preserved. Rates/costs modeled, not measured.

Next: verified inventory holds, driver profiles and routing, then AWS deployment validation. Product/engineering own implementation; legal/insurance own approvals; ops own dispatch; finance owns cost and settlement calibration. Founder approval needed for final commercial policies.

SECTION 35

# Passenger, driver & operations feature catalogue

UX-01 / P0–P2. All modules operate as one platform with role-based views; module names are logical capabilities, not mandatory microservices. Use existing requirements IDs as the engineering backlog.

| **Interface / scope**      | **Additional detailed behavior**                                                                                                                                                                                                                                              |
|----------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Passenger — P0             | Sign-up or guest/third-party booking; address/flight import, fare choices, round trip, preferred driver/backup, luggage calculator, PIN, route/status, family tracking, masked contact, receipt, refund and human support.                                                    |
| Passenger — P1/P2          | Save budget alert, trip checklist, terminal photos, offline instructions, lock-screen ETA, digital pickup sign, travel language, quiet ride, temperature and charging preferences, wallet/calendar passes; parking/public transport comparison, loyalty and multi-city later. |
| Driver — P0/P1             | Shift inspection, vehicle/credential status, availability calendar, Ride Exchange and personal QR, paired/partial offers, wait/leave guidance, net/hour and earnings targets, paid/empty mileage, tips, receipts, instant payout where supported, support/appeal.             |
| Driver — P2                | Fuel/EV charging, maintenance, car wash partners, expense/tax exports, toll reconciliation, multiple vehicles and fleet roles. External work blocks/manual calendar; authorized integration only.                                                                             |
| Operations — P0            | Live map, airport config, driver screening/inspection, safety/incident and emergency dispatch, recovery, pricing version, refund approval, reconciliation, audit and provider monitoring.                                                                                     |
| Merchant / partner — P1/P2 | Catalog, price/stock, ready time, pickup codes, proof, refunds, deposit/return, gift wrapping, event and hotel guest links, corporate billing, reporting, transparent sponsored offers.                                                                                       |

## Traveler bundle and accessibility rules

AeroBudget (flex/pool), Comfort, Family, Senior, Business, International, Vacation, WelcomeHome and Concierge are packages of existing entitlements; no separate booking logic. AeroGift/AeroRent include destination pickup or delivery and rental return on departure. Accessible assistance entitlement is never sold as an optional mandatory add-on. Allow opt-in profiles and authorized family access; never expose one passenger’s data to another.

SECTION 36

# Offer policy & progressive discount workflow

RET-05 / P1. Treat idle movement as expiring inventory. An already booked airport drop-off or driver-declared return intention is evidence for an offer, not proof of another passenger or entitlement to a discount.

| **Offer step**            | **Rule / example**                                                                                                                                                                                                                          |
|---------------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Create eligible inventory | Driver consents to route/window and acceptable payout; verify current and next bookings, airport permissions, actual traffic/cargo; assign version and hard cutoff.                                                                         |
| Select eligible interests | Find route overlap, pickup flexibility, budget, class/seat/bag fit, consent; share no other passenger details. Score incremental detour, risk, wait and expected conversion.                                                                |
| Progressive offer         | Illustrative Galveston reference \$121.15: early \$110, then \$99, \$89, down to \$79.80 only if floors remain satisfied. Trigger by remaining safe time and demand; never advertise stale reference or artificial scarcity.                |
| Hold and confirm          | Customer accepts expiring quote; temporary capacity hold and payment authorization; driver accepts or pre-authorizes bounds; commit booking, assignment, payout and policy versions atomically. On failure release hold/refund; one winner. |
| Reassess / withdraw       | Every 10 min or event. Withdraw when driver leaves, new assignment conflicts, flight/route shifts, capacity full, deadline or floor reached. Notify affected offer holders promptly; confirmed fares unchanged.                             |
| After cancellation        | Reopen only with driver consent and feasible schedule. Preserve other ride, compute fee/rebate, publish replacement discount, rerun package reserve and risk.                                                                               |

## Network efficiency and model tuning

If one driver was already returning 71 mi and another would drive 71 mi to carry the rider, combining can avoid up to 71 modeled network miles (142 → 71) before detours. If the second driver was also returning, savings may be zero. Measure baseline against matched demand, miles by vehicle and state, idling, energy (kWh/mi or gallons/mi), extra pickup detours and charging; no unsupported emissions claim.

RET-06 / P1. Optimize for incremental value plus network miles avoided subject to actual passenger savings, driver time/deadline and minimum platform contribution. Report no-match outcomes and wait errors; avoid concentrating offers unfairly. Pilot test discount depth vs conversion, cancellation and incremental contribution by corridor/time, not protected traits.

SECTION 37

# Detailed service fees & disruption examples

These are proposed launch fees, not live prices or confirmed provider agreements. Service fee is separate from product price and airport fare. Customer approves incremental cost/time; driver opts in.

| **Service**               | **Customer fee** | **Driver target** | **Platform gross** |
|---------------------------|------------------|-------------------|--------------------|
| Prepaid meal pickup       | \$7              | \$6               | \$1                |
| Grocery collection        | \$8              | \$7               | \$1                |
| 15-min shopping stop      | \$10             | \$9               | \$1                |
| 30-min meal stop          | \$20             | \$18              | \$2                |
| 60-min meal stop          | \$40             | \$36              | \$4                |
| Meet-and-greet            | \$15             | \$13              | \$2                |
| Child seat (if permitted) | \$10             | \$9               | \$1                |
| Extra luggage assistance  | \$8              | \$7               | \$1                |

Indicative allocation varies by service (not all exactly 90%). Include extra mileage, time, tax, processing, applicable insurance and opportunity cost. Avoid overlapping charge with priced stop wait. No charge for legally required assistance. Example \$7 food pickup/\$6 driver payout, 10 min and \$1 extra vehicle expense: \$5 incremental net, equivalent \$30/hr before tax; accept only if next ride protected.

## Recovery examples with financial outcomes

Paired outbound \$60 cancelled at T−45: \$15 fee. If qualifying \$35 replacement plus original \$45 inbound are completed and rebate applies, driver receives \$7.50 fee + 85% × (\$35+\$45) = \$75.50. Platform gross transport commission \$12, before expenses. If no replacement, retain eligible \$15 fee; unaffected inbound at locked terms.

Airline cancels after dispatch: no passenger fee; operations verifies event and driver costs, releases or rematches; capped compensation from reserve. If driver cancels, alternative driver can cost more but original customer fare stays locked; record reserve charge. If no feasible replacement, notify early and refund under disclosed terms.

Merchant item out of stock or delivery delayed: offer approved alternative or refund task/item according to separate terms. If driver has already collected gift/food, custody transfer or approved delivery with proof, do not strand product or cancel transport. If both parties offline, use cached pickup instructions and staffed support. Abuse, safety events and payment disputes require evidence and review.

SECTION 38

# Enterprise marketplace baseline

AeroLoop is an airport-focused multi-sided marketplace: customers buy transportation and optional destination-related services; independent drivers, merchants and fulfillment partners deliver them; the platform coordinates, collects, settles and supports them. Retain all core v2.0 features. These are design requirements, not new implemented features.

| **ID / phase**    | **Required behavior**                                                                                                                                                                        | **Acceptance evidence**                          |
|-------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------|
| **MKT-01 / P0**   | One customer account with role-scoped passenger, driver, merchant, dispatcher, finance, support and administrator access. Merchant organizations and fleets have separate memberships.       | Cross-role and cross-tenant access tests.        |
| **MKT-02 / P0**   | End-to-end ride lifecycle: search/quote, booking, payment, assignment, pickup, trip, completion, receipt, feedback, support and settlement.                                                  | Happy path and cancellation variants.            |
| **MKT-03 / P0\*** | End-to-end commerce: discover, select, reserve stock, approve, order, pay, fulfill, return/refund and settle. P0\* means mandatory before enabling commerce, not before mobility-only pilot. | Order trace through seller, driver and customer. |
| **MKT-04 / P0**   | Single order overview with independent ride, item, rental and task child records; no blanket cancellation of unaffected components.                                                          | Cancel item while ride remains booked.           |
| **MKT-05 / P1**   | Marketing, memberships, loyalty, event/group links, referral campaigns, merchant sponsorship and direct driver booking.                                                                      | Budget limits and transparent terms.             |
| **MKT-06 / P2**   | Multiple cities, currencies, languages, enterprise accounts, partner APIs and advanced merchant advertising.                                                                                 | Country/market configuration tests.              |
| **MKT-07 / P0**   | Track feature status, owner, dependencies, test ID, evidence and release flag in backlog. Never call a design implemented without tested code.                                               | Every enabled capability has launch evidence.    |

## Scope and precedence

No general-purpose taxi, warehouse network, unrestricted shopping or financial-services business is assumed. Full Amazon/Uber feature parity is not a finite acceptance criterion; the benchmark is complete transactional and operational coverage for AeroLoop’s own services. Proposed policies require owner, legal, finance and operations sign-off.

SECTION 39

# Accounts, discovery & customer experience

Passenger identity and discovery are the entry point to both rides and traveler shopping. The user may choose a direct booking without AI or a personalized assisted journey.

| **ID / phase**   | **Required behavior**                                                                                                                                             | **Acceptance evidence**                                |
|------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------|
| **ACC-01 / P0**  | Sign-up, verified email/phone, sign-in, logout, MFA where required, reset/recovery, session/device list, revoke device and deactivate account.                    | Recovery cannot bypass identity controls.              |
| **ACC-02 / P0**  | Profile, saved addresses, payment token references, language, accessibility, luggage, favorite drivers, contact/notification settings, terms version and consent. | Edit, revoke, export and delete subject to legal hold. |
| **ACC-03 / P0**  | Guest ride link with short-lived scoped token; authorized payer versus traveler; family sharing with explicit consent.                                            | Guest cannot see payer’s other orders.                 |
| **DISC-01 / P0** | Address autocomplete, airports, terminals, scheduled time, route estimates, vehicle class, passenger/luggage capacity, private/pool/flex and fare comparison.     | Invalid or stale route cannot create confirmed quote.  |
| **DISC-02 / P1** | Search/filter/sort merchants and products by route, category, size, price, inventory, readiness, dietary constraints and delivery deadline.                       | Show stale inventory as unverified.                    |
| **DISC-03 / P1** | Saved carts, favorites, recently viewed items, reorder, booking reminders, itinerary imports and price alerts.                                                    | Requote rather than reuse historical price.            |
| **DISC-04 / P1** | Optional trip-purpose recommendations, gloves/food requests by text/photo/link and destination fulfillment comparison.                                            | Confirm size, budget, safety and substitutions.        |
| **ACC-04 / P0**  | Accessible screen-reader and keyboard navigation, clear error states, localization, offline pickup instructions and human support.                                | Accessibility and connectivity regression tests.       |

## Customer privacy and UI

Do not expose precise travel plans to unrelated drivers or merchants. Before assignment, show route corridor and time only as necessary. A traveler can decline personalization and marketing without losing standard booking functionality. Payer sees financial records; traveler sees trip details required for their journey.

SECTION 40

# Booking, cart & checkout orchestration

Maintain a parent journey order plus separately versioned child ride bookings, product lines, rentals and collection/delivery tasks. One overview does not imply one legal seller or one payment intent.

| **ID / phase**    | **Required behavior**                                                                                                                                               | **Acceptance evidence**                                       |
|-------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------|---------------------------------------------------------------|
| **ORD-01 / P0**   | Server creates quote with immutable fare components, service policy, route snapshot, expiry, currency, seller, fees and tax estimate; client submits quote ID only. | Tampered or expired quote rejected.                           |
| **ORD-02 / P0**   | Capacity hold with explicit expiry and atomic driver schedule reservation; for shared rides reserve seats AND luggage, including overlapping segment capacity.      | Two customers cannot buy last seat.                           |
| **ORD-03 / P0\*** | Cart supports multiple merchants, quantities/variants, fulfillment options, rental dates, fees, taxes, substitution consent and independent refund rules.           | Price/stock revalidated at checkout.                          |
| **ORD-04 / P0**   | Checkout shows itemized total, reference fare, discounts/funders, pickup time, cancellation terms, optional items and total approved maximum.                       | Consent snapshot stored with quote.                           |
| **ORD-05 / P0**   | Authorize payment and commit holds using saga; no provider transaction inside database lock; compensate if commit fails.                                            | Timeout after payment resolved without double booking/charge. |
| **ORD-06 / P0\*** | Partial acceptance: optional item failure does not block ride; required accessible vehicle failure blocks ride; customer decides before material changes.           | Item out of stock preserves ride.                             |
| **ORD-07 / P0**   | Order timeline displays per-child status, owner, ETA, payment/refund state and actions; support sees linked evidence.                                               | Status reflects actual provider events.                       |
| **ORD-08 / P1**   | Round-trip and group checkout, traveler invitations, authorized split payments and booking amendments.                                                              | Never silently reprice confirmed legs.                        |

## State machine and invariants

Quote → held → authorization pending → confirmed → assigned → dispatched → onboard → completed; cancelled/expired/failed branches. Commerce: reserved → paid/accepted → preparing → ready → collected → delivered → return requested → returned/refunded. Payment and payout states are independent. Holds expire server-side; retries use same idempotency key; all transitions record actor, version and event ID.

SECTION 41

# Merchant, catalogue & inventory operations

Amazon-style merchant functionality is necessary if AeroLoop sells travel-related products or services directly. Begin with prepaid collection and approved local partners; enable integrated checkout only after the P0\* controls are verified.

| **ID / phase**    | **Required behavior**                                                                                                                                                                   | **Acceptance evidence**                        |
|-------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|------------------------------------------------|
| **SEL-01 / P0\*** | Merchant application, legal business and contact verification, tax/payout onboarding, agreements, locations, service hours, categories, insurance where needed and approval/suspension. | Unapproved seller cannot receive orders.       |
| **SEL-02 / P0\*** | SKU/variant IDs, title, images, size, dimensions, price, tax class, ingredients/allergens, stock, preparation lead time, pickup method, return terms and product restrictions.          | Reject prohibited or incomplete listing.       |
| **SEL-03 / P0\*** | Stock reservations with expiry, atomic decrement, replenishment and out-of-stock handling; merchant confirms actual availability.                                                       | Last unit reserved once; release on timeout.   |
| **SEL-04 / P0\*** | Order queue, accept/decline, preparation status, ready time, pickup code, receipt, delivery evidence, partial fulfillment and substitutions.                                            | No unauthorized replacement or overspend.      |
| **SEL-05 / P0\*** | Merchant cancellation, returns, refunds, defect/damage cases, resolution SLA, settlement and itemized statement.                                                                        | Refund updates ledger and inventory correctly. |
| **SEL-06 / P1**   | Merchant team roles, multiple locations, bulk listing/inventory import, sales reports, promotion builder, account health and customer feedback.                                         | Location and tenant isolation.                 |
| **SEL-07 / P2**   | Approved Shopify/Square/Toast adapters, inventory webhooks, partner marketplace feeds and sponsored placement with disclosure.                                                          | No scraping or assumed production access.      |

## Rental inventory

Rental asset or quantity availability must cover start/end time and turnover buffer. Track size/fitting, deposit authorization, pickup/return evidence, condition, damage disputes, late return, extension and independent settlement. Never automatically hold a driver liable for item damage. Regulated or unsafe goods are excluded until specifically approved.

SECTION 42

# Driver, dispatch & fulfillment marketplace

Drivers are service providers with protected schedules and agreed payouts, not unrestricted shoppers. Every physical task is assigned to an approved vehicle/driver or a contracted delivery partner.

| **ID / phase**    | **Required behavior**                                                                                                                                                       | **Acceptance evidence**                                |
|-------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------|
| **DRVX-01 / P0**  | Onboarding, documents, background check, eligibility, vehicle cleanliness/capacity, training, airport permissions, payout account, renewal reminders and suspension review. | Recheck eligibility at acceptance and dispatch.        |
| **DRVX-02 / P0**  | Online/offline, shift calendar, homebound destination, min payout, time value, wait/detour limits, breaks, EV range and external commitment blocks.                         | No overlap or unsafe assignment.                       |
| **DRVX-03 / P0**  | Ride exchange shows gross fare, locked payout, estimated costs, paid/empty miles, travel time, stops and readiness confidence. Driver may reject unaccepted ride.           | Payout visible before acceptance.                      |
| **DRVX-04 / P0**  | Dispatch, live location, passenger PIN, pickup/drop proof, safe routing, delayed readiness, cancellation, backup and lost-item workflow.                                    | PIN mismatch cannot start ordinary trip.               |
| **DRVX-05 / P1**  | Full, partial, shared and multi-segment return planning, interest offers, wait-versus-leave, route-compatible errands.                                                      | Distinguish prediction from reserved work.             |
| **FUL-01 / P0\*** | Task includes pickup code, item quantity, budget, temperature/handling, deadline, cargo capacity, proof of collection and delivery, and incremental payout.                 | Ride deadline has priority; no personal cash required. |
| **FUL-02 / P0\*** | Separate provider delivery, driver handoff, reassignment, duplicate-collection prevention and custody chain.                                                                | One valid proof per order line.                        |
| **DRVX-06 / P1**  | Driver history, earnings, payout export, expenses, ratings/appeals, referral link, fleet dashboard and training.                                                            | Driver sees own records only.                          |

## Economics and safety

Apply Sections 21–28 and 36–37. Driver time, detours, actual vehicle costs, wait risk and net income must be evaluated together. Do not claim energy savings merely because a mile becomes paid. No manual interaction while driving; use safe parked workflows and permitted hands-free navigation.

SECTION 43

# Payment lifecycle & transaction integrity

Proposed payment provider: Stripe Connect with hosted/approved payment UI and tokenized methods. The legal seller, charge model, merchant-of-record responsibilities and tax obligations must be approved before enabling live transactions.

| **ID / phase**     | **Required behavior**                                                                                                                                       | **Acceptance evidence**                        |
|--------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------|------------------------------------------------|
| **PAYX-01 / P0**   | Cards, eligible Apple Pay/Google Pay, saved payment tokens, billing details and payment consent. No raw PAN/CVV in AeroLoop storage/logs.                   | Card data never reaches backend.               |
| **PAYX-02 / P0**   | Separate authorization, capture, void, refund, dispute and payout states. Long advance bookings use approved saved method and pre-dispatch reauthorization. | Expired authorization cannot be shown as paid. |
| **PAYX-03 / P0**   | Verify webhook signatures on raw body, deduplicate by provider/event, handle out-of-order events by querying authoritative object, persist inbox and retry. | Replay 10 events: one financial effect.        |
| **PAYX-04 / P0**   | Idempotency key scoped to actor/order/operation; same key with changed parameters rejected. Ambiguous timeout reconciled before retrying with new key.      | Network timeout cannot double-charge.          |
| **PAYX-05 / P0**   | Capture disclosed amount only; extra stops, tip, approved waiting or shopping overage require valid policy/consent and authorization.                       | Unauthorized charge refused.                   |
| **PAYX-06 / P0**   | Full/partial refunds, cancellation fees, chargeback evidence, transfer reversal, failed refund/payout recovery and customer status.                         | Refund ≤ captured eligible balance.            |
| **PAYX-07 / P0\*** | Separate product/ride/rental tax and seller allocation, payment timing, return policy, reserve and driver/merchant payable.                                 | Mixed basket reconciles per line.              |
| **PAYX-08 / P1**   | Corporate invoicing, split payment and gift rides; cash, stored funds and purchased gift cards require separate regulatory approval.                        | No unapproved stored-value launch.             |

## Provider integration

Stripe separate charges and transfers is a candidate for one platform charge allocated to eligible connected accounts; other charge models may be selected by legal/finance. Provider transfers and refunds are separate operations and may require reversal or receivable recovery. Validate PCI DSS scope and provider availability before live use.

SECTION 44

# Financial ledger & worked transaction

Maintain an immutable, balanced double-entry operational subledger in integer cents by currency. Finance owns the mapping to statutory accounting; the following is an illustrative agency-model allocation, not an accounting or tax determination.

| **Customer receipt line**                                           | **Amount / beneficiary**                                                  |
|---------------------------------------------------------------------|---------------------------------------------------------------------------|
| **Regular transport \$118.15 less optimized fare discount \$41.35** | \$76.80 transport; driver \$69.12; platform \$7.68                        |
| **Modeled airport fee**                                             | \$3.00 airport payable                                                    |
| **Food collection**                                                 | \$7.00; driver \$6.00; platform \$1.00                                    |
| **Prepaid meals**                                                   | \$24.00 merchant payable                                                  |
| **Tip**                                                             | \$5.00 driver; no commission                                              |
| **Total collected**                                                 | \$115.80 = \$80.12 driver + \$24 merchant + \$3 airport + \$8.68 platform |

## Illustrative journal entries

| **Event**                          | **Debit / credit (USD)**                                                                                             |
|------------------------------------|----------------------------------------------------------------------------------------------------------------------|
| **Capture**                        | Dr processor clearing 115.80; Cr driver payable 80.12, merchant payable 24, airport payable 3, platform revenue 8.68 |
| **Processing fee (2.9% + \$0.30)** | Dr processing expense 3.66; Cr processor clearing 3.66                                                               |
| **Pay driver and seller**          | Dr driver payable 80.12 and merchant payable 24; Cr processor clearing 104.12                                        |
| **Pay airport fee**                | Dr airport payable 3; Cr processor clearing or bank 3                                                                |
| **Settlement to bank**             | Dr bank 5.02; Cr processor clearing 5.02                                                                             |

Illustrative platform contribution: \$8.68 − \$3.66 processing − \$4 modeled operating allowance = \$1.02. Driver net before taxes and additional collection costs: \$80.12 − 71×\$0.40 = \$51.72. Excludes actual tax, payout charges, merchant commissions and additional service mileage. An actual account would reconcile the provider’s transfer and bank timing separately.

LED-01 / P0: every event produces balanced journal lines exactly once; no update/delete of posted lines. LED-02 / P0: daily three-way reconciliation (internal ledger, provider balances, bank); discrepancies assigned to finance and held for review. LED-03 / P0: separate earned, available, held and paid amounts; refunds use reversal entries.

SECTION 45

# Invoices, receipts, payouts & refunds

Financial documents must be generated from verified line-level transaction data, not an AI-generated narrative. Customers and service providers see their respective records.

| **ID / phase**  | **Required behavior**                                                                                                                                                            | **Acceptance evidence**                 |
|-----------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|-----------------------------------------|
| **INV-01 / P0** | Unique immutable receipt/invoice ID, legal seller identity, order/ride reference, dates, currency, itemization, fees, discounts, taxes, tender status and masked payment method. | Document totals match posted ledger.    |
| **INV-02 / P0** | PDF/email/app receipt after payment and cancellation fee; downloadable history; refund confirmation and linked adjustment/credit note.                                           | Reissue with link, not silent edit.     |
| **INV-03 / P1** | Corporate monthly invoices, purchase order/cost center, billing contact, accounts receivable, overdue workflow and expense exports.                                              | Tenant and billing authority enforced.  |
| **SET-01 / P0** | Driver/merchant onboarding with provider KYC and bank verification; step-up authentication and cooling-off review for bank changes.                                              | Unauthorized payout destination denied. |
| **SET-02 / P0** | Payout calendar, pending/available/paid/failed states, balance statement, tips, tolls, commission, reserve, adjustments and settlement references.                               | No duplicate or premature transfer.     |
| **SET-03 / P0** | Daily reconciliation, exception queue, maker/checker approval for manual payouts, refunds and credits, export to accounting.                                                     | Every exception resolved with evidence. |
| **SET-04 / P1** | Tax forms where legally required, merchant tax reports, mileage expense export and configurable tax rules.                                                                       | Finance/legal sign-off by jurisdiction. |

## Refund and disruption example

If the \$24 meal in Section 44 is unavailable before merchant settlement, Dr merchant payable \$24 / Cr processor clearing \$24 on verified refund; customer net paid becomes \$91.80, other lines remain unchanged. If paid to merchant, reverse transfer where possible or record merchant receivable under contract; do not silently debit driver. Processing fee recovery is provider-specific. If collection also failed, separately reverse the \$7 service line and its driver/platform allocation, except any agreed eligible compensation.

SECTION 46

# My Journeys, orders & service history

Passenger and driver histories are core marketplace features, not optional reporting. Preserve the user-visible record and financial trail while limiting exposure of private location and identity data.

| **ID / phase**    | **Required behavior**                                                                                                                          | **Acceptance evidence**                        |
|-------------------|------------------------------------------------------------------------------------------------------------------------------------------------|------------------------------------------------|
| **HIS-01 / P0**   | Passenger upcoming/completed/cancelled/refunded trips with search/date filters, flight, vehicle, itemized fare, driver, timeline and receipt.  | History correctly reflects status and refunds. |
| **HIS-02 / P0\*** | Order/rental history with line items, seller, collection/delivery proof, ETA, tracking, cancellation/return eligibility and support case.      | Partial refund visible at line level.          |
| **HIS-03 / P1**   | Rebook/reorder/favorite driver, saved address, reorder available variants, annual expense and savings summary.                                 | Fresh price and availability required.         |
| **HIS-04 / P0**   | Driver completed/cancelled trips, assignments, earnings by ride/task, fee breakdown, paid and empty mileage, payout status and appeal.         | No other driver’s earnings exposed.            |
| **HIS-05 / P1**   | Filter profitability by route/time/vehicle, CSV and tax-ready export, expense entry and mileage correction audit.                              | Actual vs estimated cost labeled.              |
| **REV-01 / P0**   | Two-way ratings after completed service, verified-review markers, moderation, reporting and appeal. No retaliation or protected-trait scoring. | One review per eligible party/service.         |
| **SUP-01 / P0**   | Help center, case creation, lost item, fare dispute, safety and cleanliness complaint, support status and evidence.                            | Support scoped to case and user.               |

## Screen requirements

Passenger: Home, Book, My Journeys, Orders, Deals, Shop, Rentals, Preferred Drivers, Payments, Receipts, Notifications, Support and Privacy. Driver: Dashboard, Exchange, Calendar, Active Ride, Readiness, Tasks, Return Planner, History, Earnings, Payouts, Vehicle, Documents and Support. Merchant: Catalogue, Inventory, Orders, Returns, Promotions, Settlement and Account Health. Admin: Dispatch, Approvals, Finance, Campaigns, Security, Support and Analytics.

SECTION 47

# Deals, promotions, loyalty & funding

AeroDeals must support both optimization-generated discounts and conventional marketing campaigns. Distinguish reduction in service cost from a subsidy that protects the already agreed driver or merchant payout.

| **ID / phase**   | **Required behavior**                                                                                                                           | **Acceptance evidence**                        |
|------------------|-------------------------------------------------------------------------------------------------------------------------------------------------|------------------------------------------------|
| **DEAL-01 / P1** | Flash return, partial route, paired journeys, flexible-window, pool, off-peak, repeat driver, group/community and round-trip offers.            | Verified capacity and feasible schedule.       |
| **DEAL-02 / P1** | Campaigns: codes, first ride, referral, loyalty, merchant/corporate sponsorship, product bundle, recovery credits and seasonal offers.          | Eligible user, time, market and SKU rules.     |
| **DEAL-03 / P1** | Versioned budget, funder, per-user limits, minimum spend, stacking precedence, expiration, inventory and reference price; show total savings.   | Atomic redemption and budget reservation.      |
| **DEAL-04 / P1** | Interest list with consent, target price, route/time flexibility; offer expiry, hold, acceptance and invalidation after capacity changes.       | Expired or stale offer cannot charge.          |
| **DEAL-05 / P1** | Prevent referral self-dealing, duplicate accounts, refund farming and fake empty legs; abuse review with appeal.                                | Simulated simultaneous redemptions bounded.    |
| **DEAL-06 / P1** | Nonwithdrawable promotional credits: issuance, expiry, redemption, return/reversal and separate cash/credit funding. No cash-equivalent claims. | Ledger balances and policy rules enforced.     |
| **DEAL-07 / P2** | Membership and business benefits, sponsored merchant placement, campaign ROI and transparent ad labels.                                         | Cancellation/renewal consent and budget tests. |

## Example: marketing subsidy versus efficient ride

For an \$80 fare with 15% commission, driver is promised \$68. A \$5 platform-funded discount gives customer \$75; platform gross becomes \$7. Payment processing \$2.48 (rounded), modeled operating cost \$4; contribution \$0.52, below a \$1 floor. With \$2 merchant sponsorship, contribution \$2.52 before sponsor collection cost. Do not reduce the driver’s \$68. Alternatively quote a genuinely cheaper matched ride before acceptance using return economics and disclose its payout.

SECTION 48

# Cybersecurity & trust architecture

Security requirements apply to passenger, driver, merchant, support, administrative, AI and partner interfaces. Use AWS Well-Architected Security, OWASP ASVS, API Security Top 10 and MASVS as verification baselines.

| **ID / phase**  | **Required behavior**                                                                                                                                    | **Acceptance evidence**                                             |
|-----------------|----------------------------------------------------------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------|
| **SEC-01 / P0** | Cognito managed identity, MFA for privileged users, role + object ownership checks on every API, scoped guest tokens and step-up for bank/admin changes. | Negative tests across all roles/tenants.                            |
| **SEC-02 / P0** | Production REST API Gateway + WAF, throttles, CloudFront for web, TLS, controlled origins, input size/schema validation and abuse controls.              | Direct origin bypass and rate tests.                                |
| **SEC-03 / P0** | Least-privilege IAM per function, temporary GitHub OIDC credentials, no root/long-lived keys, encrypted Secrets Manager and rotation.                    | CI and runtime permission review.                                   |
| **SEC-04 / P0** | Encrypt DynamoDB/S3; KMS keys and access policy; isolate driver documents; signed short-lived upload/download; quarantine and malware scan.              | Public access blocked; malware test.                                |
| **SEC-05 / P0** | Mobile secure storage, no secrets in bundle, session revocation, minimal cached location, app integrity risk signals and patch lifecycle.                | MASVS and lost-device test.                                         |
| **SEC-06 / P0** | CloudTrail, CloudWatch alarms, tamper-resistant audit records, sensitive-data redaction, security incident runbooks and controlled access review.        | Detect account and payout misuse.                                   |
| **SEC-07 / P0** | Threat modeling, SAST, dependency/SBOM, secret/IaC scanning, DAST, penetration test and remediation gates.                                               | No unresolved critical/high launch risk without approved exception. |
| **SEC-08 / P0** | AI least-privilege tool access, untrusted external content, schema validation, no autonomous purchases, no unrestricted refunds.                         | Injection and unauthorized action tests.                            |

Architecture decision: v0.4 HTTP API is sandbox only. Production requires REST API with WAF (or separately reviewed equivalent front door with origin bypass prevented). GuardDuty, Security Hub and centralized security logs are production candidates, not deployed services. \$100 development budget does not waive production controls.

SECTION 49

# Privacy, fraud, safety & communications

Treat future travel dates, home addresses, GPS, identity documents and bank references as sensitive. Collect only what is needed and separate operational access from analytics.

| **ID / phase**   | **Required behavior**                                                                                                                                          | **Acceptance evidence**                                    |
|------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------|------------------------------------------------------------|
| **PRIV-01 / P0** | Data inventory, classification, purpose/consent, retention and deletion matrix, privacy request workflow, legal holds and vendor agreements.                   | Export/delete test across child records.                   |
| **PRIV-02 / P0** | Live location limited to booking and authorized participants; readiness confirmed/inferred/stale; expiration and revocation. No immigration record collection. | Former driver cannot track traveler.                       |
| **PRIV-03 / P0** | Restricted support access, masked identifiers, no sensitive logs, audit on access, breach triage and applicable reporting deadlines.                           | Incident tabletop and access audit.                        |
| **FRD-01 / P0**  | Risk checks for stolen payment, account takeover, fake rides, no-show manipulation, GPS anomalies, payout change and promotion abuse.                          | Suspicious action held for review.                         |
| **SAFE-01 / P0** | Emergency help, share trip, PIN, route deviation review, two-way reporting, accessible service and non-discrimination.                                         | Escalation and safe handoff tested.                        |
| **NOT-01 / P0**  | Push/SMS/email and in-app inbox for booking, flight changes, readiness, payment, receipt and safety. Delivery tracking, retry and duplicate prevention.        | Critical alerts have fallback.                             |
| **NOT-02 / P1**  | Marketing opt-in, preferences, opt-out, quiet hours where applicable, campaign localization and delivery rate limits.                                          | Opt-out suppresses marketing, not required service alerts. |
| **CASE-01 / P0** | Case ID, booking/order references, severity, owner, evidence, SLA, escalation, appeal and resolution; audited financial adjustment.                            | Urgent disruption reaches staffed operations.              |

## Retention and compliance decisions

Proposed: stop shared location at trip end/cancellation, retain precise telemetry only for documented short operational/safety period; preserve required accounting and statutory records separately. Final periods, jurisdiction-specific rights and incident timelines require counsel and insurance review. Never retain raw payment card data or unnecessary biometrics.

SECTION 50

# AWS services, data contracts & resilience

Implement a modular serverless backend rather than one microservice per product label. Existing v0.4 remains the sandbox baseline; the following target must be built and tested before paid use.

| **Layer**                    | **Production design and release gate**                                                                                                                                |
|------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **Clients / edge**           | React Native, Next.js, CloudFront; Cognito; REST API Gateway + WAF. Secure client sessions and role checks.                                                           |
| **Domain commands**          | Lambda for booking, orders, payments, ledger, inventory, promotions, support; validated server-side state machines.                                                   |
| **Persistence**              | DynamoDB transactions/conditional versions for holds and ledger; S3 encrypted documents; evaluate PostgreSQL/PostGIS for richer scheduling/accounting when justified. |
| **Event backbone**           | EventBridge, SQS + DLQ, Step Functions for sagas; transactional outbox/inbox, idempotent consumers, replay and reconciliation.                                        |
| **Optimization / AI**        | OR-Tools on bounded worker/Fargate as needed; Bedrock tool calling for intent, recommendations and explanation. Domain services decide constraints and transactions.  |
| **Provider gateway**         | Versioned adapters for Maps, FlightAware, Stripe, Checkr, delivery/retail partners; timeouts, circuit breakers, sandbox fixtures and permission checks.               |
| **Observability / recovery** | Correlation IDs, metrics, traces, alerts, AWS Budgets, PITR, backup restore tests, incident and rollback runbooks.                                                    |

## API commands and records

POST /quotes, /holds, /orders, /bookings, /assignments, /payment-intents, /refund-requests, /offers/redeem, /returns; GET /journeys, /orders, /receipts, /payouts; provider webhook endpoints isolated. All mutating operations carry idempotency key, actor and version. Store Order/Line, Ride/Assignment, InventoryHold, Quote, Payment/Refund, LedgerJournal/Line, Settlement, Invoice, Campaign/Redemption, Consent, SupportCase and AuditEvent with immutable IDs and references.

REL-01 / P0: no silent loss of confirmed bookings/financial records; proposed pilot RPO ≤ 15 min and RTO ≤ 4 hr for disaster recovery, with daily reconciliation and manual dispatch fallback. RPO does not authorize losing a payment; reconcile provider truth after restore. Target 99.9% critical API availability, p95 read \< 500 ms / command \< 2 s excluding external workflows; validate under pilot load.

SECTION 51

# AI enablement, integrations & operating controls

Intelligence must support transactions rather than become the source of truth. Forecasting and recommendation tools must be evaluated against actual data and constrained by authorized domain commands.

| **ID / phase**   | **Required behavior**                                                                                                                                             | **Acceptance evidence**                                  |
|------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------|----------------------------------------------------------|
| **AIX-01 / P0**  | Structured intent → verified search/quote → customer approval → domain command → verified result. AI cannot fabricate availability, prices or completed orders.   | Tool output and consent checked.                         |
| **AIX-02 / P1**  | Return planner compares confirmed full/partial ride, wait EV, predicted demand, no-match and compatible tasks. Reevaluate when new events arrive.                 | No prediction shown as confirmed.                        |
| **AIX-03 / P1**  | Flight readiness model, fare/discount recommendation and demand forecast with calibrated uncertainty, drift, fallback and human override.                         | Backtest by corridor/time; no protected-trait targeting. |
| **AIX-04 / P1**  | Concierge recommends gloves, meals, gifts, groceries, rentals and destination delivery with actual readiness and approved spending.                               | Shopping never jeopardizes flight.                       |
| **INTX-01 / P0** | Maps/routing, flight status, payment and KYC providers, email/push/SMS, airport rules. Fake adapters for development; no live capability without contract/access. | Contract tests and failure simulations.                  |
| **INTX-02 / P1** | Retail prepaid collection, delivery backup, approved Uber/Lyft business transport, Instacart links and merchant systems.                                          | Partner authorization and coverage verified.             |
| **INTX-03 / P2** | Hotel, cruise, event, calendar, eSIM, equipment rental, corporate expense and affiliate integrations.                                                             | Data sharing consent and partner terms.                  |

## Admin and financial operations

Role-separated control center for dispatch, KYC, seller account health, price/policy versions, feature flags, payment/reconciliation, invoice adjustments, returns, promotions, disputes, safety, security and audit. Maker/checker for sensitive financial or eligibility overrides. Dashboards track completion, lateness, empty miles, driver net/hour, conversion, contribution, refunds, chargebacks, inventory failures and support SLA.

SECTION 52

# Acceptance, release gates & traceability

All new requirements in Sections 38–52 are planned unless independently verified. The previous v0.4 baseline contains 77 previously reported local tests; no new application code is changed in this documentation revision. A release must map every enabled feature to automated and/or manual evidence.

| **Scenario / linked scope**   | **Required launch acceptance**                                                                                                  |
|-------------------------------|---------------------------------------------------------------------------------------------------------------------------------|
| **T-ENT-01 / ACC, SEC, PRIV** | Wrong user/role/tenant denied for history, receipt, location, seller listing and payout. Revoked token fails.                   |
| **T-ENT-02 / ORD, DEAL, SEL** | Concurrent last seat/item/offer: at most one reservation; expired hold releases; stale quote fails.                             |
| **T-ENT-03 / PAYX, LED**      | Timeout, duplicate webhook, reordering, capture retry and partial refund: no double charge; balanced journals.                  |
| **T-ENT-04 / INV, SET**       | Receipt equals ledger, refund produces credit record; failed transfer recoverable; bank change step-up.                         |
| **T-ENT-05 / FUL, DRVX**      | Gloves unavailable, food late, flight delayed, driver cancels: preserve unaffected ride/items and approved payout.              |
| **T-ENT-06 / HIS, REV, SUP**  | Cancelled and completed records accessible to correct party; receipt, support and rebook work; reviews verified.                |
| **T-ENT-07 / FRD, DEAL**      | Fake accounts, self-referral, budget race, GPS anomaly: block or review without penalizing legitimate user.                     |
| **T-ENT-08 / REL, AIX**       | Provider outage, lost network, restore, AI injection and unauthorized action: deterministic fallback and audit.                 |
| **T-ENT-09 / regulatory**     | Approved operating model, TNC/airport permits, insurance, payment/tax treatment, accessibility, privacy and PCI scope verified. |

## Release sequence

R0: v0.4 sandbox + requirements traceability. R1 mobility-only paid pilot: P0 account, secure checkout, verified driver, dispatch, recovery, payment ledger, receipts/history, support, privacy/security and launch approvals. R2 optimization: P1 pairing/interest/flash/pool, flight readiness and earnings. R3 commerce: all P0\* gates plus concierge, seller orders/returns/settlements. R4 growth: loyalty, partnerships, rentals and multi-market. No live service behind an incomplete gate.

SECTION 53

# Reference register & decisions to approve

The following official sources were used for the enterprise gap expansion on December 11, 2026. They establish relevant capabilities and engineering practices, not proof of AeroLoop access, contractual approval or compliance.

| **Source**                                     | **Official reference**                                                                                  |
|------------------------------------------------|---------------------------------------------------------------------------------------------------------|
| **Uber ride receipt and trip history**         | https://help.uber.com/riders/article/getting-a-trip-receipt?nodeId=846f6cad-6f27-492a-9e0b-d2f056e1298e |
| **Amazon Seller Central**                      | https://sell.amazon.com/tools/seller-central                                                            |
| **Amazon order management**                    | https://sell.amazon.com/blog/amazon-order-management                                                    |
| **AWS security pillar**                        | https://docs.aws.amazon.com/wellarchitected/latest/security-pillar/                                     |
| **AWS WAF and REST API**                       | https://docs.aws.amazon.com/apigateway/latest/developerguide/apigateway-control-access-aws-waf.html     |
| **OWASP web, API, mobile verification**        | https://owasp.org/projects/asvs/ ; https://api-security.owasp.org/ ; https://mas.owasp.org/             |
| **Stripe transfer reversal / payment capture** | https://docs.stripe.com/api/transfer_reversals ; https://docs.stripe.com/api/payment_intents/capture    |

## Decision register — open

Founder/product: final market scope, rate card, commission, cancellation, wait policy, promotions, membership and merchant terms. Finance/legal: payment charge model, seller of record, tax, reserves, refund liability, provider contracts and PCI. Operations: staffed support, verified airport rules, driver service standards, merchant SLAs and backup capacity. Engineering/security: production REST/WAF migration, identity lifecycle, ledger implementation, data retention, restoration and independent security review. AWS/GitHub accounts and deployment remain pending; \$100/month is development target, not production estimate.

Completeness rule: maintain the original 37 sections plus these 16 new sections, resolve overlaps using explicit precedence, and review backlog at every release. No blanket claim that every feature of Amazon/Uber has been replicated. This document is the master design baseline, with a pending implementation and validation register.

SECTION 54

# Service packages & price integrity

Standard, Business and Executive are service tiers, distinct from vehicle size, matching mode and trip purpose. Genuine additional services must justify the price. Fees are configurable development assumptions.

| **Tier**  | **Vehicle eligibility** | **Fee / reserved time** | **Target benefits**                                                     |
|-----------|-------------------------|-------------------------|-------------------------------------------------------------------------|
| Standard  | All approved classes    | \$0 / 0 min             | Private ride, luggage assistance, flight-aware pickup.                  |
| Business  | Comfort, SUV, Premium   | \$20 / +15 min          | Comfort, extra waiting, flexible rescheduling, priority support.        |
| Executive | Premium                 | \$50 / +30 min          | Premium vehicle, extended wait, meet-and-greet, flexibility, concierge. |

PKG-01 / P0: Version catalogue, eligibility, fee, reserve and benefits; show itemized price and terms. Any passenger may choose any tier. No tier depends on expense reimbursement. Benefits remain planned until fulfillment workflows pass release gates.

PKG-02 / P0: Fee added to selected vehicle rate; reserved waiting increases modeled work time and booking duration. Extra platform allowances \$2 Business / \$5 Executive. Existing \$20/hr driver net and \$1 contribution floors remain. Existing cancellation policy applies in sandbox; production flexibility requires cutoffs, capacity revalidation, waiver criteria and make-whole driver compensation.

| **Route / tier**    | **Total** | **Driver payout** | **Net/hour** | **Margin** |
|---------------------|-----------|-------------------|--------------|------------|
| Katy Standard       | \$80.75   | \$66.09           | \$20.15      | \$5.01     |
| Katy Business       | \$115.45  | \$95.58           | \$29.05      | \$7.22     |
| Katy Executive      | \$214.25  | \$179.56          | \$50.36      | \$16.17    |
| Galveston Standard  | \$121.15  | \$100.43          | \$20.75      | \$9.90     |
| Galveston Business  | \$163.15  | \$136.13          | \$28.13      | \$12.98    |
| Galveston Executive | \$295.25  | \$248.41          | \$48.20      | \$25.97    |

Actual v0.5 output: off-peak, 2 passengers/2 bags, 45 mi/60 min Katy or 71 mi/90 min Galveston, modeled \$3 airport fee, no stops, Sedan/Comfort/Premium respectively. Katy Standard Comfort \$95.45, Premium \$164.25; service fees are additional. Executive price requires calibration. Net excludes income taxes; contribution excludes fixed overhead.

PKG-03 / P0: Persist tier and policy snapshot in quotes, bookings, assignment, history, invoice and refund. Driver sees reserved time and payout. Reject unsuitable class and conflicting schedule; no repricing on acceptance. Conditional savings previews Standard-only until verified package economics.

SECTION 55

# Corporate travel & employer policies

AeroBusiness separates company-funded and personal journeys. Trip purpose and service tier are independent. Business travel does not automatically qualify for personal rewards.

| **ID / priority** | **Requirement / acceptance**                                                                                                                                                                                                          |
|-------------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| BIZ-01 / P0\*     | Business/personal profiles, company cost center, project code, billing address, payment ownership and approvals. Employer admins access only authorized business records; never personal history or home itinerary exports.           |
| BIZ-02 / P0\*     | Employer sets allowed tiers, spending ceilings, routes, payment methods, rewards ownership and redemption. Reject or route out-of-policy transactions for approval before charge.                                                     |
| BIZ-03 / P0\*     | Corporate billing, travel arrangers, delegated bookings, monthly invoices, expense exports, offboarding and adjustments. Prevent duplicate reimbursement.                                                                             |
| BIZ-04 / P0\*     | No inflated reimbursable prices with undisclosed cashback, gift cards, fake fees or employee-only rebates. Charge actual services, disclose rebates, keep accurate receipts.                                                          |
| BIZ-05 / P1       | Employer may disable rewards, retain them for company transportation or expressly authorize employee personal use. Unknown policy defaults to no business-funded personal redemption. Written policy and counsel/CPA review required. |
| BIZ-06 / P1       | Expense CSV first; approved Concur or other expense platform, SSO and travel policy integrations later.                                                                                                                               |

## Worked scenarios

A \$100 actual Standard ride is invoiced at \$100. A \$120 Business package must deliver real enhanced services and itemize the actual terms. Do not charge \$120 for a \$100 ride and privately return \$20 to the employee. A separately disclosed employer-approved benefit requires legal/tax review, ownership and correct accounting; not a default package.

Employer disallows Executive → compliant alternatives. Change business trip to personal → authorize personal payment; never duplicate the charge. Employee departure → revoke delegation, determine rewards owner. Partial refund → credit note and adjust reward base. Government/procurement travel → disable rewards unless explicitly cleared.

P0\* applies before enabling corporate features. Sources: Texas Penal Code §32.43, https://statutes.capitol.texas.gov/getstatute.aspx?Code=PE&Value=32 ; IRS Publication 463, https://www.irs.gov/publications/p463 . No blanket legality or tax exemption implied.

SECTION 56

# AeroRewards & Amazon gift cards

Rewards are funded from approved platform or merchant budgets, not an undisclosed employer overcharge or reduction of locked driver payout. All rates are proposed.

| **Reward design** | **Policy**                                                                                                                                                                                                       |
|-------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Accrual           | Personal 1%; eligible business 2%; optional Silver 1%, Gold 2%, Platinum 3%. One applicable base rate, not additive. Exclude pass-through fees, tips, tax, refunded charges and reward-funded portions.          |
| Redemption        | 100 points = \$1 proposed. Personal/family rides, eligible commerce, Amazon gift cards (\$10/\$25/\$50/\$100). No cash withdrawal. Employer permission required for business-funded personal rewards.            |
| Membership        | Silver 0–19, Gold 20–49, Platinum 50+ eligible rides/year. Tier benefits subject to published terms and margin budgets.                                                                                          |
| Ledger            | Pending → earned → reserved → redeemed/expired/reversed. Append-only, integer points, source transaction, owner, policy, funding source and idempotency key.                                                     |
| Gift cards        | Amazon Incentives API after onboarding. Step-up auth, atomic points reservation, unique provider ID, encrypted claim code, delivery and reconciliation. Uncertain issuance: query provider; never blindly retry. |
| Refund/fraud      | Prevent duplicate accounts/self-referral abuse; reverse points after refund; spent points enter reviewed recovery under terms, no unauthorized card charges.                                                     |

REW-01 / P0\*: Accrue after paid completed service. REW-02: Validate policy and ownership at accrual and redemption. REW-03: Two requests cannot spend the same points. REW-04: Reconcile provider issuance and funding with ledger. REW-05 / P1: Referral, merchant-sponsored and family reward campaigns.

## Economics

Four \$80 rides/month × 12 × 2% = \$76.80 annual rewards, 7,680 points. At \$80 eligible fare, 15% commission \$12, driver \$68, processor \$2.62, operating allowance \$4. Contribution before reward \$5.38; after \$1.60 reward \$3.78. Minimum \$1 contribution permits at most \$4.38 platform-funded reward. A flash ride with \$1.06 contribution allows \$0.06 additional reward unless approved subsidy funds the difference.

Track reward liability and expense under CPA-approved accounting, clear expiration terms, redemption limits and fraud controls. Gift card API: https://developer.amazon.com/incentives-api ; https://developer.amazon.com/docs/incentives-api/digital-gift-cards.html . Legal, employer, tax and provider approvals required. Rewards not implemented in v0.5.

SECTION 57

# AeroTicket — actual advance ticket data

Primary external demand signal must be observed issued/paid airline tickets for future travel, not forecasts. Reservations and modeled data may be stored separately with distinct provenance; never substitute them for actual counts.

| **ID / priority** | **Requirement / acceptance**                                                                                                                                                                                                           |
|-------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| TKT-01 / P0\*     | Licensed aggregate active ticket counts by as-of date, future travel date, airport, local arrival/departure time window, flight if available, direction and ticket status. Preserve observed/reservation/forecast distinction.         |
| TKT-02 / P0\*     | Request actual ground-origin ZIP, residence ZIP or finer allowed aggregate geography. Label purchaser, billing or point-of-sale ZIP proxies separately. Inbound actual ground destination is not air destination or assumed residence. |
| TKT-03 / P0\*     | Party-size distribution; new sales, voids, refunds, itinerary changes; connecting vs Houston O&D; carrier/channel coverage. Deduplicate sources and segments. Snapshot counts are not incremental sales.                               |
| TKT-04 / P0\*     | Daily or contract cadence, license, source ID, schema version, freshness, coverage. Validate time zone/DST, counts, codeshares, suppress small cells, quarantine invalid files. Missing data is not zero demand.                       |
| TKT-05 / P1       | Compare counts with own confirmed bookings, opt-in interest and driver schedules/capacity. Any conversion to ride demand is an estimate, separately labeled.                                                                           |
| TKT-06 / P1       | Aggregate ZIP/time campaigns and return offers only; no individual travel buyer lists, vacant home inference or household targeting.                                                                                                   |

## Vendor evaluation

| **Provider**       | **Product and unresolved data requirement**                                                                                        |
|--------------------|------------------------------------------------------------------------------------------------------------------------------------|
| ARC                | Travel Demand + Market Locator: actual ticket sales and ZIP analysis; joint ZIP/time resolution and ground ZIP meaning unverified. |
| OAG / Cirium       | Forward GDS bookings and flight details; require actual ticketed subset, not reservations.                                         |
| ForwardKeys / IATA | Actual Air Tickets / MarketIS; request observed-only; IATA combines tickets and modeled estimates.                                 |
| FlightBI           | Request observed-only forward ZIP data; monthly ZIP data/forecasts do not satisfy requirement unless validated.                    |

Sources: https://www2.arccorp.com/traveldemand ; https://www2.arccorp.com/products-participation/products/market-locator/ ; https://www.oag.com/passenger-booking-data ; https://helpdesk.cirium.com/s/article/13645840101915-Introducing-the-Advance-Booking-Report ; https://www.iata.org/en/services/data/passenger-traffic/market-intelligence . No vendor confirmed actual ground destination ZIP by hour.

SECTION 58

# Capacity, campaigns & data partnerships

Observed ticket volumes are a market signal, not confirmed ground rides. Optimize paid miles and energy efficiency, preserving flight deadlines and existing commitments.

Synthetic desired record: Dec 20, 06:00–09:00 departure, IAH, ZIP 77494, 185 active ticketed passengers; ZIP 77450, 142. Arrivals 09:00–12:00, 160 local passengers with verified ground destination ZIP 77494 if available. Example 327 departing passengers × 24% illustrative rideshare share / 1.6 passengers per booking ≈49 potential rides; only 12 actual AeroLoop confirmed bookings in this example. Plan confirmed 12 first and estimate incremental demand separately.

| **ID / priority** | **Decision workflow**                                                                                                                                                                                       |
|-------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| CAP-01 / P1       | Flight times are not ground pickup times. Apply airline lead times, traffic, baggage/customs uncertainty, local O&D and scheduled driver commitments.                                                       |
| CAP-02 / P1       | Offer ZIP-based advertising and discounts only against verified capacity. Opt-in interest includes price ceiling, window, party size and notification consent.                                              |
| CAP-03 / P1       | Campaign budget, geography, availability, expiry, atomic reservation, no oversell, opt-out, attribution and holdout measurement. Do not target individual flight purchasers.                                |
| CAP-04 / P1       | Driver wait/reposition decision uses incremental payout, costs, time and commitments. Ticket counts are not booking probabilities without calibrated conversion.                                            |
| DATA-01 / P0\*    | S3 raw aggregates → validated Parquet → derived ZIP/hour summaries via Athena. EventBridge/Lambda, dead letter queue, KMS, retention, access logs. Bedrock explains verified metrics, never invents counts. |
| PART-01 / P2      | Airline/OTA/hotel widget after ticket purchase: voluntary ground details, referral settlement, consent and data minimization. Agreements pending.                                                           |

## Data procurement and outreach

Describe Houston airport pickup/drop-off operations and empty return losses, without revealing AeroLoop design. Request actual issued tickets for 1–90 days, flight times, party size, ZIP semantics, O&D versus connections, updates for voids/changes, samples, coverage, API/files, price and license for aggregate planning and geo marketing. No PII.

Previously identified vendor contacts were removed from this public copy; keep them in private notes and reverify before sending. Deliverability untested. Commercial data costs outside \$100 cloud budget; sample acceptance before purchase.

SECTION 59

# Cloud selection & comparable cost model

Retain AWS for the v0.5 sandbox and initial pilot engineering. GCP is a strong greenfield mobile alternative; Azure is attractive for Microsoft-centric enterprise customers. None is universally cheapest. Compare after introductory credits and with production security.

| **Layer**         | **AWS**                            | **Google Cloud**                  | **Azure**                                    |
|-------------------|------------------------------------|-----------------------------------|----------------------------------------------|
| Compute / API     | Lambda + API Gateway               | Cloud Run                         | Functions Flex + optional APIM               |
| Identity          | Cognito                            | Firebase Auth / Identity Platform | Entra External ID                            |
| DB / files        | DynamoDB / S3                      | Firestore / Cloud Storage         | Cosmos DB / Blob                             |
| Events / workflow | SQS / EventBridge / Step Functions | Pub/Sub / Cloud Tasks / Workflows | Service Bus / Event Grid / Durable Functions |
| AI / analytics    | Bedrock / Athena                   | Vertex AI / BigQuery              | Microsoft Foundry / Fabric                   |
| Security          | WAF + protected API                | Cloud Armor + load balancer       | Front Door / WAF                             |
| Existing code     | SAM + boto3 local                  | New adapters / IaC                | New adapters / IaC                           |

## Core workload — USD/month before free allowances

1M API executions × 200ms, 0.5 GiB RAM; Cloud Run 1 vCPU, request billing, concurrency 1. 2M reads, 1M writes (small items/documents); Cosmos modeled 1 RU/read, 5 RU/write = 7M RU. US single-region. AWS HTTP API ingress; direct GCP/Azure endpoints; NOT equivalent WAF protection.

| **Meter**                    | **AWS** | **GCP** | **Azure** |
|------------------------------|---------|---------|-----------|
| Compute + requests / ingress | \$2.87  | \$5.45  | \$3.00    |
| DB operations                | \$0.88  | \$1.50  | \$1.75    |
| Core subtotal                | \$3.74  | \$6.95  | \$4.75    |

AWS 100k GB-s × \$0.000016667 + \$0.20 requests + \$1 HTTP API; reads \$0.125/M, writes \$0.625/M. GCP 200k vCPU-s × \$0.000024 + 100k GiB-s × \$0.0000025 + \$0.40 requests; reads \$0.30/M, writes \$0.90/M. Azure 100k GB-s × \$0.000026 + \$0.40 requests; 7M RU × \$0.25/M. Subtotal rounded from unrounded rates (row rounding may differ by \$0.01). At 10× traffic: about \$37.42 / \$69.50 / \$47.50 before allowances. Concurrency can reduce Cloud Run costs; transactions, indexes and payload size change database usage.

Excludes storage, WAF, load balancer, backups, egress, identity add-ons, logs, AI, external APIs and taxes. Not complete bill or binding price. Free grants may favor GCP at low traffic. Validate actual usage and regional pricing; do not migrate based on a few dollars or introductory credits.

SECTION 60

# Cloud budget, release gates & evidence

Keep the agreed \$100 AWS monthly development target. Use one cloud, not three parallel environments. Reassess secure production costs and measured resource consumption before commercial launch.

| **AWS monthly development allocation** | **Target** |
|----------------------------------------|------------|
| API, functions and jobs                | \$10       |
| Database, files and backups            | \$15       |
| Auth, secrets and keys                 | \$10       |
| WAF, front door and hosting            | \$15       |
| Logs, metrics and alerts               | \$10       |
| Bedrock experiments                    | \$20       |
| Queues and workflows                   | \$5        |
| Contingency                            | \$15       |
| Total                                  | \$100      |

Eligible new accounts: GCP \$300/90 days; AWS \$100 initial, up to \$200 total; Azure starter/startup credits subject to eligibility. Azure Front Door Standard \$35/month base, Premium \$330/month base. AWS WAF and Google Armor also add policy/rule/request and ingress costs. Obtain equivalent secure architecture calculator estimates before pilot. Apply for startup credits where eligible; no awards assumed.

Portability: isolate repository, event bus, secrets, identity and AI adapters from Python domain logic; use OpenAPI, Parquet and portable tests. Migration requires equivalent concurrency, idempotency, ledger and recovery evidence. No multi-cloud production at startup.

| **Scope**        | **Status / gate**                                                                                                                                                                  |
|------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| PKG-01–03        | v0.5 implements catalogue, fees, reserve, quote/booking metadata and schedule guard. 87 tests pass (77 regression + 10 new); local HTTP smoke passed. Benefit fulfillment pending. |
| BIZ / REW        | Design only. Employer policy, payments, ledger, gift card, tax/legal and fraud tests pending.                                                                                      |
| TKT / CAP / PART | Design only. Licensed sample, data coverage, ZIP definitions, cost, privacy and partner approval pending.                                                                          |
| AWS / GitHub     | SAM preserved; no live deployment, cloud tests, production security or repository creation. \$100 target is not a hard cap.                                                        |

Pricing sources, Dec 12, 2026: aws.amazon.com/lambda/pricing/ ; aws.amazon.com/api-gateway/pricing/ ; aws.amazon.com/dynamodb/pricing/ ; cloud.google.com/run/pricing ; cloud.google.com/firestore/pricing ; learn.microsoft.com/azure/azure-functions/functions-consumption-costs ; learn.microsoft.com/azure/cosmos-db/plan-manage-costs ; azure.microsoft.com/en-us/pricing/details/frontdoor/ . Calculators: calculator.aws ; cloud.google.com/products/calculator ; azure.microsoft.com/en-us/pricing/calculator/ .
