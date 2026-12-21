# RideGuru business requirements and acceptance checklist

**Review handoff for Claude · 21 December 2026 · Proposed requirements · 132 checks**

Use this file to assess the rider, driver, business and operations journeys. Start with [main at bafa839](https://github.com/kumarvvin/RideGuru/tree/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3) and compare the current target branch. The findings describe a source review. All acceptance checks start **Not run**. A linked file is a starting point for investigation, including when the link points to a design document.

| Review order | Checks | First decision to verify |
| --- | ---: | --- |
| [1. Identity, vehicles and safety](#identity) | 35 | Can this person drive this car for this particular trip? |
| [2. Booking and live trips](#booking) | 40 | Do both phones show the same booking, pickup time and driver? |
| [3. Payments and reconciliation](#payments) | 20 | Can every cent be traced to an authorized transaction and recipient? |
| [4. Business and dispatch](#dispatch) | 24 | Can the driver actually fulfill every accepted commitment? |
| [5. Production readiness](#production) | 13 | Do those guarantees survive concurrency, outages and real phones? |

## How to review

1. Record the target SHA and compare with [project context](PROJECT_CONTEXT.md), the [API contract](api/app-openapi.json) and [co-development guidance](CO_DEVELOPMENT.md). Check open work before proposing a fix. Tips already landed in [PR 97](https://github.com/kumarvvin/RideGuru/pull/97). Reconcile [garage work 102](https://github.com/kumarvvin/RideGuru/issues/102) and the upgrade branches separately. Verify what actually reached the target.
2. **Gap** means the reviewer did not locate the behavior. **Partial** means some steps exist. **Simulated** depends on fixtures or local behavior. **Branch** identifies separate work. **Review risk** is a hypothesis to reproduce. Correct outdated findings with evidence.
3. **P0** blocks release of the affected workflow. **P1** is required for full operation. **P2** is an enhancement. These are proposed priorities. A policy awaiting approval stays blocked wherever it affects the result.
4. Check each item only after a successful test in the intended mode. Exercise the normal path, a rejected request, a retry and a relevant role or state change. Compare the client, server response, persisted records and downstream messages. Use synthetic identities and test payments. Keep sensitive material out of GitHub.
5. Return one row per ID using the format below. Group failures by shared cause and identify existing issues or PRs before proposing new work. This checklist authorizes review only. Follow repository governance for implementation and release.

| ID | Verdict | SHA, mode, client, date | Expected and observed result | Redacted evidence | Owner and next action |
| --- | --- | --- | --- | --- | --- |
| ETA-01 | Not run | Pending | One alert for one assignment | Pending | Reviewer to run pickup scenario |

Use **Pass**, **Fail**, **Partial**, **Blocked** or **Not run**. A demo pass cannot establish pilot or production behavior. Report missing hardware or provider access as blocked.

## Rules shared by all five areas

- Use stable IDs for riders, drivers, businesses, vehicles, bookings, legs, assignments and payments. Preserve prior revisions. Record actor, role, reason, event time in UTC, local service time zone, policy version and correlation ID on each material change.
- Derive identity and business membership from the authenticated session. Validate permissions, ownership, required fields, allowed values, references and current state on the server. Return an actionable field error or conflict. Reject unauthorized access without exposing another person's information.
- Require a command ID and expected revision for changes. A retry with the same payload returns the original outcome. A changed payload under the same ID fails. Persist the transition, audit entry and pending notification atomically. A rejected command must leave no unintended reservation, charge or message.
- Treat the next sections as proposed business outcomes. Map them to existing states and fields before adding any schema. Where policies differ by market or service, persist the applied version and effective dates.

<a id="identity"></a>

## 1. Driver identity, vehicle registration and passenger safety

**Eligibility decision.** Check the driver, the active vehicle, the driver's right to use it and service eligibility separately at activation, offer acceptance and trip start. For scheduled trips check coverage through expected completion. Missing, expired, inconsistent or suspended evidence blocks the affected action and gives a correction path. If a hold arises in transit, escalate to operations for a safe resolution and prevent new assignments. Never silently replace the driver.

**Evidence record.** Link the subject, document type, issuing authority, protected reference, effective and expiry dates, verification source, review outcome, reviewer, decision time and reason. Distinguish uploaded, under review, approved, rejected, expired and revoked. A replacement upload creates a pending revision. The applicant cannot approve it. A photo or valid VIN checksum alone cannot establish authenticity.

**End-to-end test.** Approve car A and submit car B with the same plate in the same jurisdiction and overlapping validity. Route the conflict to review. Try switching cars after booking and starting with a different driver. The rider must see the approved assignment, can report a mismatch without starting, and retains access to help. Verify the six-digit pickup PIN remains separate from identity verification.

### Identity and eligibility

- [ ] **ID-01 · Identity proofing** · P0 · [Simulated](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_verification.py)
  - **Baseline** — License, face and records checks use test scenarios.
  - **Rule** — Bind driver to verified identity, license issuer, class, restrictions, expiration, check result and vendor reference. Handle inconclusive results with review.
  - **Check** — A plausible uploaded image without independent verification never activates driving.

- [ ] **ID-02 · Account sharing and substitute driver** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_verification.py)
  - **Baseline** — A pickup PIN verifies a trip interaction. It cannot identify the person driving.
  - **Rule** — Add risk-based live identity checks at shift start, device change or credible mismatch. Provide manual review and accessible fallback.
  - **Check** — The account holder’s friend cannot begin a new shift using only the holder’s session.

- [ ] **ID-03 · Rider identity card** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — Main uses a sample plate and driver identifier.
  - **Rule** — Show approved first name, current photo, vehicle image, make, model, color, plate state, full plate and verified assignment. Hide document IDs.
  - **Check** — Driver or car change refreshes both apps and invalidates the old PIN before boarding.

- [ ] **ID-04 · Wrong driver or vehicle** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_verification.py)
  - **Baseline** — Generic safety reporting lacks dedicated pickup resolution.
  - **Rule** — Offer mismatch before PIN, safe cancellation, rematch, evidence preservation and urgent review. Keep rider contact private.
  - **Check** — Mismatch blocks start and automatic rider penalty. Replacement requires a new identity check.

- [ ] **ID-05 · Work eligibility review** · P0 · [Simulated](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_verification.py)
  - **Baseline** — Demo has fixed document categories and renewal logic.
  - **Rule** — Use professionally reviewed eligibility rules, valid-through dates, accepted alternatives, evidence, recheck trigger and reasoned appeal. Minimize sensitive data.
  - **Check** — Unsupported evidence goes to human review. An unverified renewal cannot silently extend access.

- [ ] **ID-06 · Screening lifecycle** · P0 · [Simulated](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_verification.py)
  - **Baseline** — Synthetic background and driving checks.
  - **Rule** — Version check scope, consent, provider, completion date, recheck schedule, disputes, notices and final reviewer decision.
  - **Check** — An open dispute remains traceable. A stale check cannot become a fresh clearance on restart.

- [ ] **ID-07 · Legacy driver migration** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_verification.py)
  - **Baseline** — Legacy profiles without verification records may remain eligible.
  - **Rule** — Explicitly migrate synthetic fixtures separately from verified accounts. Require current evidence before real activation.
  - **Check** — A migrated profile with no verification record cannot accept a live job.

- [ ] **ID-08 · Fatigue and shift limits** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_verification.py)
  - **Baseline** — Availability can expire. Sustainable working-time policy needs definition.
  - **Rule** — Track online, driving, break and rest intervals across sessions. Include proposed next trip and return time.
  - **Check** — Going offline and online cannot reset an active rest requirement.

- [ ] **ID-09 · Driver training** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_verification.py)
  - **Baseline** — Profile flags lack a learning workflow.
  - **Rule** — Training modules, languages, accessible assistance, airport procedures, equipment, completion evidence and retake dates.
  - **Check** — Expired required training blocks the affected service with a clear renewal task.

- [ ] **ID-10 · Reputation and driver choice** · P1 · [Branch](https://github.com/kumarvvin/RideGuru/blob/3a5981e41b7498bb68d1727e61433b2ecd70358b/docs/UPGRADE_BRIEF_GAPS.md)
  - **Baseline** — Offer rating work is on a branch.
  - **Rule** — Display verified completed trips, rating count, minimum sample, languages and accessibility skills. Moderate abusive feedback.
  - **Check** — New drivers display insufficient history instead of a misleading zero-star rating.

### Vehicle registration and approval

- [ ] **CAR-01 · Vehicle garage** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Issue #102 has separate branch code and synthetic documents.
  - **Rule** — Carry over up to five cars, one active, ownership, lifecycle, approval revision and immutable assignment vehicle ID. Prevent concurrent switches.
  - **Check** — Two simultaneous activations leave one active. No booked ride silently changes car.

- [ ] **CAR-02 · VIN validation** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Branch checks length, check digit, year code and duplicate VIN.
  - **Rule** — Normalize VIN, match decoded make, model, year, body and document VIN. Handle legacy IDs and transfer disputes by review.
  - **Check** — Valid check digit with wrong make fails review. Concurrent duplicate submissions create one vehicle.

- [ ] **CAR-03 · Registration authenticity** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Branch captures dates and photo fixtures.
  - **Rule** — Issuer, jurisdiction, plate, VIN, registered owner, use authority, effective and expiry dates, verification reference and status. Match trusted records.
  - **Check** — A future expiry on a mismatched registration does not activate a car.

- [ ] **CAR-04 · Plate lifecycle** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Branch uses TX plate format checks.
  - **Rule** — Normalize by jurisdiction, track plate type, temporary tags, replacement date and active uniqueness. Keep historical ride snapshot.
  - **Check** — Two cars cannot use the same active state and plate. A plate change triggers review.

- [ ] **CAR-05 · Borrowed or leased car** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/eligibility.py)
  - **Baseline** — A use-authorized flag lacks an evidence lifecycle.
  - **Rule** — Record owner consent, permitted drivers, lease restrictions, validity and revocation. Keep document data away from rider views.
  - **Check** — Revoked permission stops future dispatch for this driver and preserves trip evidence.

- [ ] **CAR-06 · Insurance validation** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Date and coverage flags exist.
  - **Rule** — Carrier, masked policy, permitted use, named driver or exception, covered VIN, coverage period, verification source, cancellation and review date.
  - **Check** — Policy valid today but expiring before tomorrow’s trip ends fails assignment.

- [ ] **CAR-07 · Inspection and emissions** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Branch contains fixed dates and county assumptions.
  - **Rule** — Version rules by jurisdiction, vehicle type, fuel, model year, exemption, effective date and approved evidence. Use local time zone instead of fixed offset.
  - **Check** — Exempt car follows documented exception. Renewal at daylight-saving boundary uses correct local date.

- [ ] **CAR-08 · Independent evidence checks** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Garage projection derives multiple flags from overall approval.
  - **Rule** — Separate title, recall, roadworthiness, belts, AC, inspection and coverage attestations. Each needs evidence, reviewer and expiry.
  - **Check** — A passed photo review cannot mark an unresolved recall or missing insurance as verified.

- [ ] **CAR-09 · Vehicle pictures and corrections** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Branch relies on fixture categories.
  - **Rule** — Require exterior, plate, cabin, seats and trunk evidence. Link each angle, quality result, capture time, revision and rejection reason.
  - **Check** — Unreadable plate requires targeted recapture. Replacing evidence invalidates the earlier decision.

- [ ] **CAR-10 · Class and tier rules** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Existing vehicle classes differ from service packages.
  - **Rule** — Version age, door, body, seat, luggage and premium criteria. Store allowed classes and driver opt-in separately from Standard, Business and Executive.
  - **Check** — A qualifying XL can opt into smaller jobs. A premium package cannot be assigned to an unapproved sedan.

- [ ] **CAR-11 · Cargo and accessibility** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/eligibility.py)
  - **Baseline** — Seat-dependent bag checks exist. Equipment is synthetic.
  - **Rule** — Record luggage dimensions, folded seats, mobility equipment, child seat type and installation readiness on each car.
  - **Check** — Six riders with bags cannot book a vehicle rated for those bags only with rear seats folded.

- [ ] **CAR-12 · Permit and equipment carryover** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Branch projects airport permissions and equipment from prior profile.
  - **Rule** — Scope permits and equipment to applicable driver, vehicle and airport. Require evidence for each transfer.
  - **Check** — Switch cars and verify previous car’s airport authorization and child seats do not automatically qualify the new car.

- [ ] **CAR-13 · Expiration and holds** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Branch proposes reminders, pauses and annual checks.
  - **Rule** — Check at offer, award, preflight and start through estimated trip end. Trigger replacement of unstarted rides. Define safe handling for active trips.
  - **Check** — Expiry during a delayed trip alerts operations. Never silently exchange a driver mid-trip.

- [ ] **CAR-14 · Cleanliness and car reports** · P1 · [Branch](https://github.com/kumarvvin/RideGuru/blob/0c96c53ca310262972b9016a4ffbf89d98591dab/backend/vehicles.py)
  - **Baseline** — Existing daily flags. Branch adds reporting and holds.
  - **Rule** — Daily checklist, report category, evidence, duplicate detection, independent review, appeal and reinstatement. Review proposed 48h reporting window.
  - **Check** — Two reports from one trip count once. Severe damage routes to urgent review.

- [ ] **CAR-15 · EV and maintenance readiness** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/eligibility.py)
  - **Baseline** — Fuel data planned. No trip-energy safeguard evidenced.
  - **Rule** — Usable range, battery age of reading, reserve, charging breaks, service due and out-of-service intervals.
  - **Check** — A long return pair exceeding available range cannot be represented as feasible.

### Passenger protection and response

- [ ] **SAFE-01 · Trusted contacts** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Trip links exist. No complete emergency contact workflow.
  - **Rule** — Verified contact, relationship, consent, default sharing, revoke, expiry and blocked contact. Support riders and drivers.
  - **Check** — Revoked contact receives no future alerts. Wrong contact cannot access trip history. #90

- [ ] **SAFE-02 · SOS lifecycle** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Emergency guidance and safety cases exist.
  - **Rule** — Visible action, emergency call option, minimal location, vehicle, direction, incident ID, delivery status, human escalation and mark safe.
  - **Check** — No connection shows call fallback. Failed delivery never says help is on the way. Test in drill mode.

- [ ] **SAFE-03 · Unexpected stop and deviation** · P0 · [Branch](https://github.com/kumarvvin/RideGuru/blob/3a5981e41b7498bb68d1727e61433b2ecd70358b/docs/UPGRADE_BRIEF_GAPS.md)
  - **Baseline** — Phase B proposes a stationary check. Route deviation remains open.
  - **Rule** — Use planned stops, route confidence, elapsed dwell, device accuracy and trip state. Escalate missed safety responses under approved rules.
  - **Check** — A traffic light does not trigger a crisis. Unexplained prolonged stop offers a private check-in.

- [ ] **SAFE-04 · Block and never rematch** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Reporting is separate from future matching.
  - **Rule** — Store private block, scope, time, exceptions and appeal. Apply to manual dispatch, owner-only requests, shared trips, saved drivers and recovery.
  - **Check** — A blocked driver cannot reappear through a backup offer. Never disclose who blocked them. #94

- [ ] **SAFE-05 · Emergency evidence** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Case codes exist. Secure evidence lifecycle missing.
  - **Rule** — Allow consented attachment, type, size, access controls, custody history, retention, legal hold and appeal.
  - **Check** — Support sees only permitted evidence. A download is auditable and expiry removes ordinary access.

- [ ] **SAFE-06 · Safety case operations** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Reviewer workflow exists.
  - **Rule** — Severity, staff owner, response deadline, isolation, escalation, independent decision, appeal, notification and post-incident review.
  - **Check** — A critical case gets an owner and escalation even when primary reviewer is offline.

- [ ] **SAFE-07 · Live trip link privacy** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Sharing exists.
  - **Rule** — Verify revocation, recipient scope, expiry, access history and post-trip redaction. Prevent onward exposure of exact home or contact data.
  - **Check** — Old link fails after revoke or trip end. A new trip requires new consent.

- [ ] **SAFE-08 · Trip communication** · P1 · [Simulated](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Messaging and masked calls are simulated.
  - **Rule** — Real relay, delivery/read state, language help, abuse report, expiry, fallback and consented pickup image.
  - **Check** — Driver reassignment ends the old channel. Rider phone number remains hidden.

- [ ] **SAFE-09 · Support and lost items** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Signed-in help and cases exist.
  - **Rule** — Searchable help, response target, case transcript, masked return coordination, handoff proof and optional agreed return fee.
  - **Check** — Lost-item follow-up works after archive. Withdrawing contact consent immediately ends coordination.

- [ ] **SAFE-10 · Ratings integrity** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Feedback exists with limited visibility.
  - **Rule** — Verified party only, one per role and trip, blind publication, tags, moderation, appeal and retry handling.
  - **Check** — Retried rating counts once. A safety tag creates a private review without exposing reporter.

<a id="booking"></a>

## 2. Booking correctness, arrival notifications and live trip experience

**Booking contract.** Save pickup and destination coordinates and labels, stops in sequence, passenger and luggage counts, special needs, service tier, pickup window and zone, quote ID and expiry, currency, payer, selected business and fallback consent. Validate positive capacity, valid coordinates, distinct route points and a feasible time. Require clarification for ambiguous local times. Show a revised quote and obtain acceptance before committing material changes.

**Trip control.** Distinguish requested, assigned, en route, arrived, in progress and completed. A reservation without a named driver must explicitly show assignment pending. Only the current assignment can signal arrival or start. Reject skipped transitions, replayed start codes and cancellation after completion. Stop location sharing and pending pickup reminders when their purpose ends.

**Five-minute test.** Use driver-to-pickup road time in seconds before display rounding. With a fresh en-route fix, 301 → 300 → 270 → 340 → 299 produces one “Driver arriving in 5 min” alert. A first fix at 120 seconds shows the actual two-minute estimate. Deduplicate by booking, pickup revision, assignment and threshold. Recheck status before sending. Rescheduling invalidates old reminders. If GPS is stale, show last update and withhold the countdown. Arrival requires separate evidence.

### Booking and quotes

- [ ] **BOOK-01 · Account access and recovery** · P0 · [Simulated](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — Local accounts and simulated phone codes.
  - **Rule** — Verified contact, recovery, new-device checks, session list, revoke all, rate limits, staff MFA and audit trail.
  - **Check** — Lost phone revocation ends all old sessions. Duplicate contact goes through recovery.

- [ ] **BOOK-02 · Delete or export account** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — No complete self-service exit flow found.
  - **Rule** — Verify identity, show open obligations, export, restrict further processing, record retention exceptions and deletion confirmation.
  - **Check** — A pending payout is resolved without deleting accounting evidence. #89

- [ ] **BOOK-03 · Profiles and preferences** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — Basic identities and Spanish support exist.
  - **Rule** — Preferred name, verified phone/email, locale, accessible communication, notification settings, personal and business profiles.
  - **Check** — Profile edit does not rewrite a past invoice or expose private contact details.

- [ ] **BOOK-04 · Saved places** · P1 · [Branch](https://github.com/kumarvvin/RideGuru/blob/3a5981e41b7498bb68d1727e61433b2ecd70358b/docs/UPGRADE_BRIEF_GAPS.md)
  - **Baseline** — Home and work are device-local in phase B.
  - **Rule** — Account-scoped saved addresses, label, coordinates, entrance, edit, delete, sync and privacy controls.
  - **Check** — Switching accounts hides the previous rider’s addresses. Deletion syncs across devices. #92

- [ ] **BOOK-05 · Quiet ride and comfort** · P1 · [Branch](https://github.com/kumarvvin/RideGuru/blob/3a5981e41b7498bb68d1727e61433b2ecd70358b/docs/UPGRADE_BRIEF_GAPS.md)
  - **Baseline** — Branch adds quiet, temperature, pet and luggage preferences.
  - **Rule** — Persist per trip, distinguish request from requirement, show driver acknowledgement, allow mid-trip quiet toggle.
  - **Check** — Quiet mode suppresses casual prompts while keeping safety alerts audible or visible.

- [ ] **BOOK-06 · Accessibility and assistance** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — Equipment requests exist. Fulfillment is synthetic.
  - **Rule** — Separate service animal, pet, folding chair and accessible vehicle needs. Record assistance and compatible capacity without diagnosis.
  - **Check** — A required ramp cannot be matched to an unverified vehicle. Assistance stays visible after reassignment.

- [ ] **BOOK-07 · Same-area city trip** · P0 · [Review risk](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/eligibility.py)
  - **Baseline** — Address route allows same area. Eligibility requires distinct zones for city exemption.
  - **Rule** — Base city eligibility on valid distinct points and direction. Apply airport checks only to an airport endpoint.
  - **Check** — Two different Katy addresses accept an eligible city-only driver. Identical points are rejected.

- [ ] **BOOK-08 · Address quality** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — Server search and optional road routes exist.
  - **Rule** — Store source, precision, unit, address confidence and confirmed coordinates. Require correction for street-only results.
  - **Check** — A missing house number cannot silently place pickup at street midpoint.

- [ ] **BOOK-09 · Quote integrity** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/quotes.py)
  - **Baseline** — Rate cards and route fallback exist.
  - **Rule** — Bind quote ID, version, route source, options, capacity, fees, currency and expiry to the final request. Require consent to changed total.
  - **Check** — Route fallback or stale fare generates a visible replacement quote before charging.

- [ ] **BOOK-10 · Offer comparison** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_market.py)
  - **Baseline** — Offers, caps and withdrawal exist.
  - **Rule** — Include estimated arrival range, verified car, rating count, all-in price, expiry and payment method. Preserve driver choice.
  - **Check** — An expired offer cannot win while a refreshed offer is displayed.

- [ ] **BOOK-11 · Book now across modes** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — Signed-in pilot disables instant award.
  - **Rule** — Reserve rider funds and driver time atomically. Handle two simultaneous acceptances and failed payment.
  - **Check** — Exactly one winner, one authorization and no orphan reservation.

- [ ] **BOOK-12 · Book for someone else** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — Owner-entered rides do not cover all guest scenarios.
  - **Rule** — Separate booker, traveler, payer, notification consent, PIN recipient and support access.
  - **Check** — Guest receives pickup details without access to the booker’s payment history.

- [ ] **BOOK-13 · Recurring trips** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — Repeat one ride exists.
  - **Rule** — Frequency, local time, end date, exceptions, driver preference, per-occurrence confirmation and skip rules.
  - **Check** — Skipping one school or commute date leaves future instances unchanged.

- [ ] **BOOK-14 · Return itinerary changes** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — Atomic two-leg creation exists.
  - **Rule** — Link legs, display both states and costs, select one or both for edit or cancellation, validate travel feasibility again.
  - **Check** — Delayed outbound creates a return conflict prompt without silently cancelling the return.

- [ ] **BOOK-15 · Change car, seats or luggage** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — Initial booking captures requirements.
  - **Rule** — Version passenger count, child seats, bag sizes and class. Recheck capacity and disclose rematch and price effects.
  - **Check** — Adding a fifth passenger forces suitable capacity before confirmation.

- [ ] **BOOK-16 · Change destination** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — Pickup edits exist. Drop-off amendment missing.
  - **Rule** — New point, detour, revised quote, driver response, rider acceptance, payment difference and audit history.
  - **Check** — Driver declines or payment fails and original trip remains valid. #93

- [ ] **BOOK-17 · Stops and detours** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — Planned stop allowances exist.
  - **Rule** — Ordered addresses, duration, actual arrival/departure, free time, approved overrun cost and schedule impact.
  - **Check** — Adding a grocery stop mid-trip requires both parties and warns about next pickup.

- [ ] **BOOK-18 · Pickup notes and special items** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — No structured oversized-item workflow found.
  - **Rule** — Record sports gear, stroller, dimensions and special handling. Require explicit capacity confirmation.
  - **Check** — A long golf bag triggers cargo confirmation even if bag count is one.

- [ ] **BOOK-19 · Extended service types** · P2 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/itineraries.py)
  - **Baseline** — No dedicated hourly or out-of-area flow found.
  - **Rule** — Separate rental hours, distance allowance, overtime, return mileage and service area policy.
  - **Check** — An out-of-area request receives a supported quote or clear refusal before payment.

### Pickup and live tracking

- [ ] **ETA-01 · Five-minute arrival alert** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_tracking.py)
  - **Baseline** — Stage and point exist. No automatic threshold found.
  - **Rule** — Use fresh road ETA, driver en route, assigned pickup and assignment revision. Alert once when crossing from over 5 to ≤5 min or first reliable estimate inside window.
  - **Check** — 7→5→4→6→5 sends one alert. A new driver gets a new alert cycle. Cancel or arrival suppresses queued alerts.

- [ ] **ETA-02 · Pickup countdown and distance** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_tracking.py)
  - **Baseline** — Scheduled pickup and trip duration are different from time to reach the rider.
  - **Rule** — Show road minutes, distance, estimated clock time, source, age, and driver card. Keep scheduled time separate.
  - **Check** — At 9:41 with 5 minutes remaining show 9:46. A 45-minute ride duration never becomes pickup ETA.

- [ ] **ETA-03 · Unreliable GPS** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_tracking.py)
  - **Baseline** — Points expire after 30 seconds. No reliable arrival prediction from stale data.
  - **Rule** — Check accuracy, observation order, age, route quality and implausible jumps. Hide estimate when stale. Keep manual messaging.
  - **Check** — A 31-second-old point or tunnel outage cannot trigger arrival, a fee or no-show.

- [ ] **ETA-04 · Changes in ETA** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_tracking.py)
  - **Baseline** — No late-arrival notification policy found.
  - **Rule** — Record promised window, projected arrival, tolerance, prior alert and recovery. Notify rider of material drift and offer help.
  - **Check** — A delay after the 5-minute alert produces a revised ETA without repeating the original alert.

- [ ] **ETA-05 · Background delivery** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_tracking.py)
  - **Baseline** — Foreground refresh and inbox do not guarantee delivery.
  - **Rule** — Store event ID, recipient, channel consent, locale, delivery result and expiry. Deduplicate push, in-app and approved fallback. Avoid sensitive lock-screen data.
  - **Check** — With phone locked, missed push is visible on reopen. Replaced driver’s message is discarded.

- [ ] **ETA-06 · Pickup reminders** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_tracking.py)
  - **Baseline** — Scheduled bookings lack a complete reminder ladder.
  - **Rule** — Configurable rider and driver reminders, acknowledge, snooze, timeout and escalation. Rebase after flight change.
  - **Check** — A moved 1:30 ride cancels old reminders and prompts acknowledgement at the new time.

- [ ] **ETA-07 · Actual arrival proof** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_tracking.py)
  - **Baseline** — Driver can mark arrived. Street side, dwell and disputed arrivals need rules.
  - **Rule** — Use accuracy-aware pickup radius, dwell, authorized zone and timestamp. Provide audited fallback for garages or weak signal.
  - **Check** — A car passing on the opposite freeway cannot start billable waiting.

- [ ] **ETA-08 · Pickup instructions** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_tracking.py)
  - **Baseline** — Chat exists. Persistent entrance instructions are missing.
  - **Rule** — Gate, building, entrance, landmark, curb side, accessible route and optional expiring photo. Reveal only to assigned driver.
  - **Check** — After reassignment old driver loses access. New driver sees current note. #91

- [ ] **ETA-09 · Smart pickup pin** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_tracking.py)
  - **Baseline** — Search and navigation landed. Precise repositioning needs completion.
  - **Rule** — Drag or adjust pin by keyboard, show reverse address, walking distance and pickup restrictions. Requote after movement.
  - **Check** — Moving across a terminal boundary changes the suggested zone and requires confirmation. #86

- [ ] **ETA-10 · Ride-now supply** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/web/app.html)
  - **Baseline** — An approximate pickup message is not a supply-backed estimate.
  - **Rule** — Per vehicle class show availability, pickup range, confidence and quote expiry. Display scheduled fallback.
  - **Check** — Zero eligible drivers gives an honest unavailable state, never a fixed ten-minute promise.

- [ ] **ETA-11 · Approach map** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_tracking.py)
  - **Baseline** — Location display exists with test data.
  - **Rule** — Road geometry, driver bearing, accessible text alternative, recenter, walking directions and last-known indicator. Respect withdrawal.
  - **Check** — An expired location disappears even with a frozen network. No simulated movement is labelled live.

- [ ] **ETA-12 · Arrival contact loop** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_tracking.py)
  - **Baseline** — Messages exist but rider readiness is not a complete handshake.
  - **Rule** — Actions for coming out, need more time, wrong entrance and cannot find driver. Require response before escalation.
  - **Check** — Rider requests an extra five minutes. Driver sees impact on next pickup and can decline safely.

### Flight and airport exceptions

- [ ] **AIR-01 · Real flight data** · P0 · [Simulated](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/flight_tracking.py)
  - **Baseline** — RG simulations and signed-in flight plans use different flows.
  - **Rule** — Provider ID, airline, operating carrier, flight date, destination, terminal, scheduled and actual gate times, freshness, status and fallback.
  - **Check** — Yesterday’s flight with the same number never moves today’s ride. Stale data prompts manual confirmation.

- [ ] **AIR-02 · Pickup shift consent** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/flight_tracking.py)
  - **Baseline** — Demo can move pickup. Signed-in plan has separate decisions.
  - **Rule** — Define authoritative trigger, late tolerance, earliest permitted time, response deadline, reminder and backup. Keep original and revised time.
  - **Check** — Early flight never advances pickup without consent. Late flight cannot incur a no-show during review.

- [ ] **AIR-03 · Cancellation and diversion** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/flight_tracking.py)
  - **Baseline** — Flight holds exist.
  - **Rule** — Handle missed connection, diversion, different airport, duplicate feed, overnight rebooking and rider already landed. Recheck permit and fare.
  - **Check** — IAH diversion to HOU requires a new feasible destination and driver acknowledgment.

- [ ] **AIR-04 · Airport wayfinding** · P1 · [Branch](https://github.com/kumarvvin/RideGuru/blob/3a5981e41b7498bb68d1727e61433b2ecd70358b/docs/UPGRADE_BRIEF_GAPS.md)
  - **Baseline** — Branch guide uses sample doors.
  - **Rule** — Verified terminal, carrier, level, door, pickup zone, baggage exit, accessible path, walking time, effective dates and closures.
  - **Check** — A closed zone reroutes both apps to the same approved point. Unknown door is never invented.

- [ ] **AIR-05 · Airport readiness** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/flight_tracking.py)
  - **Baseline** — Immigration and baggage stages exist.
  - **Rule** — Timestamp readiness, synchronize baggage, customs, walking and curb status with staging and wait policy.
  - **Check** — Driver remains staged until ready. Missing rider updates trigger contact instead of an automatic fee.

- [ ] **AIR-06 · Airport queue** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/flight_tracking.py)
  - **Baseline** — No managed lot queue evidenced.
  - **Rule** — Airport-specific check-in, permit, lot boundary, queue rank, grace, exit and dispatch exceptions.
  - **Check** — A driver leaving the lot cannot hold a stale queue position indefinitely.

- [ ] **AIR-07 · Mass delay response** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/flight_tracking.py)
  - **Baseline** — Individual disruption handling exists.
  - **Rule** — Group impacted rides, detect capacity shortages, prioritize commitments, provide broadcast and manual assignment with audit.
  - **Check** — A storm shifting 50 flights creates one case per impacted booking without duplicate notices.

- [ ] **AIR-08 · Departure deadline** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_flight.py)
  - **Baseline** — Check-in risk advisory exists.
  - **Rule** — Work backward from departure, terminal, baggage, required buffer, road traffic and stops. Show latest safe departure.
  - **Check** — A new stop that threatens check-in requires explicit warning and alternatives.

- [ ] **AIR-09 · No-show and cancellation** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/flight_tracking.py)
  - **Baseline** — Review states and timing checks exist.
  - **Rule** — Lock original and amended pickup, arrival proof, grace, contact attempts, flight exception, fault, waiver and appeal. Show fee first.
  - **Check** — Moving pickup shortly before cancelling cannot bypass review. Driver absence never creates rider dues.

<a id="payments"></a>

## 3. Payment integrity, tips, refunds and financial reconciliation

**Money record.** Store integer minor units, currency, payer, beneficiary, ride and assignment, component, policy version, provider reference, original transaction, idempotency key and timestamps. Separate authorizations, captures, direct collections, tips, fees, refunds, disputes and transfers. Track pending, confirmed and failed outcomes independently. A timeout stays pending until resolved. Never infer collection from ride completion.

**Control totals.** Balance debits and credits per currency. Limit new refunds to captured amounts less prior successful and pending refunds for that component. Release a failed refund reservation only after definitive failure. Keep corrections as linked entries. Match provider transactions, ledger balances and payouts by settlement date. Send differences to a named reviewer with age, amount and resolution history.

**Worked test.** Capture a $100 fare and $10 tip for A. Refund $20 of fare twice using the same request ID. Expect $80 net fare, $10 tip and $90 net collected before fees. A further $81 fare refund fails. Replaying provider events cannot create a second refund or payout. If B replaced A before collection, require fresh tip consent. Check both the rider receipt and driver statement.

### Payment lifecycle

- [ ] **PAY-01 · Gratuity choices** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/tips.py)
  - **Baseline** — PR #97 delivers 15/20/25% rounded presets and a custom amount.
  - **Rule** — Offer optional $3/$5/$10 shortcuts from the screenshot, skip, custom and clear fee-inclusive confirmation. Keep existing choices configurable.
  - **Check** — A $5 tip shows the driver amount, extra fee and revised total before submission. No preselection.

- [ ] **PAY-02 · Tip amount consistency** · P1 · [Review risk](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/web/app.html#L2067-L2092)
  - **Baseline** — Web enforces whole dollars $1–200. API accepts positive cents up to 20,000.
  - **Rule** — Choose one range and precision for web, phone and API. Reserve zero for removal. Bound generated presets.
  - **Check** — Check 1¢, 99¢, $1, $200 and $200.01. No preset submits a rejected value.

- [ ] **PAY-03 · Tip recipient on reassignment** · P0 · [Review risk](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py#L903-L918)
  - **Baseline** — Planned tip lives on the ride. Release code does not visibly clear it.
  - **Rule** — Bind intent to assignment and driver. Void or ask again on replacement. Show both identities in private audit.
  - **Check** — A $10 tip intended for driver A cannot be paid to B without renewed consent.

- [ ] **PAY-04 · Tip settlement and reversals** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/tips.py)
  - **Baseline** — Simulated capture and payout exist. Fare refund is separate.
  - **Rule** — Tip ID, consent time, processor reference, cash confirmation, refund reason, reversal journal and net payout. Keep tips outside commission.
  - **Check** — Retry after timeout produces one tip. Late tip after payout is paid once. A tip dispute leaves fare traceable.

- [ ] **PAY-05 · Tip fee policy** · P1 · [Review risk](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_market.py)
  - **Baseline** — Quick demo uses 5% on an in-app tip and pilot uses 2.9%.
  - **Rule** — Decide approved fee basis and integer rounding. Show direct tips with no card charge. Reconcile pilot and demo fixtures.
  - **Check** — $10 yields $0.50 versus $0.29 today. The displayed cost must match the charged policy.

- [ ] **PAY-06 · Receipt and rating sequence** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/tips.py)
  - **Baseline** — Receipt, tips and feedback exist in separate flows.
  - **Rule** — Present final total, itemized fare, tip, fees, driver share, rating, tags and optional feedback with independent completion.
  - **Check** — Skipping feedback cannot prevent payment, tipping or access to the receipt.

- [ ] **PAY-07 · Payment authorization** · P0 · [Simulated](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Synthetic checkout and direct pay demos exist.
  - **Rule** — Tokenized payment method, authorization per rider and leg, expiry, incremental authorization, void, capture status and reconciliation.
  - **Check** — Decline after another rider authorizes releases unused funds. Duplicate confirmation never captures twice.

- [ ] **PAY-08 · Payment method continuity** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Direct or in-app choice is demo-only.
  - **Rule** — Lock method, collection time, currency, amount due, acknowledgment and dispute. Require compatible backup driver.
  - **Check** — Direct-pay ride cannot silently switch to card collection after replacement.

- [ ] **PAY-09 · Collected versus outstanding** · P0 · [Review risk](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/payment_choice.py)
  - **Baseline** — Direct totals use completed rides, with unconfirmed count separately.
  - **Rule** — Separate expected, requested, collected, overdue, disputed, reversed and outstanding amounts by method.
  - **Check** — A completed unpaid $80 direct job adds $80 due and $0 received until confirmed.

- [ ] **PAY-10 · Wait charges** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/payment_choice.py)
  - **Baseline** — No complete charge calculation found.
  - **Rule** — Version free time by service, verified start, pause exclusions, end event, rate, cap, running display, waiver and evidence.
  - **Check** — At grace boundary no fee. Flight hold and inaccessible pickup stop the clock. #95

- [ ] **PAY-11 · Toll and parking extras** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Itemized rider-approved pass-through missing.
  - **Rule** — Record toll segment, parking facility, timestamp, amount, evidence, inclusion in quote, rider approval and appeal.
  - **Check** — A toll already included in the quote cannot be added twice. #95

- [ ] **PAY-12 · Other charge rules** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Stops have modeled allowances. Extra-service charges need consent.
  - **Rule** — Publish pet, excess cargo, stop overrun, cleaning and damage rules. Require evidence and review for adjustments.
  - **Check** — No charge for a preference alone. A disputed damage amount stays pending.

- [ ] **PAY-13 · Refund self-service** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Pilot refund request exists outside the principal app contract.
  - **Rule** — Expose partial and full requests, reason, evidence, status, decision, destination and expected timeline. Keep tip separate.
  - **Check** — Refund retries cannot exceed captured balance. Rider sees the decision and updated receipt.

- [ ] **PAY-14 · Disputes and reconciliation** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — No live provider reconciliation evidenced.
  - **Rule** — Match bank settlement, processor events, ride, chargeback, refund, payout, tip and fee. Track exceptions with named owner.
  - **Check** — Out-of-order and duplicate events reconcile once. Unmatched deposits stay in review.

- [ ] **PAY-15 · Driver payouts** · P0 · [Simulated](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Synthetic wallet and reviewer actions exist.
  - **Rule** — Verified payee, destination change controls, available versus held funds, payout batch, failure, return and reconciliation.
  - **Check** — A failed payout restores payable exactly once. Daily journal balances by currency.

- [ ] **PAY-16 · Split payments** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Shared rides do not equal splitting a single bill.
  - **Rule** — Payer invitation, consent, maximum share, cents remainder, fallback payer, expiry and separate refunds.
  - **Check** — One invitee declines. Remaining payer must consent to the shortfall before charge.

- [ ] **PAY-17 · Advance deposits and dues** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — No complete collections workflow evidenced.
  - **Rule** — Publish deposit, balance, refund deadline, authorization renewal and disputed dues rules. Require explicit agreement.
  - **Check** — Unresolved prior fee cannot be hidden in a new fare.

- [ ] **PAY-18 · Booking and invoice numbers** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Internal IDs and receipts exist.
  - **Rule** — Stable public booking reference, leg suffix, invoice ID, issuer, service date, payment status, corrections and accessible export.
  - **Check** — Retry returns same booking reference. Refund produces a linked credit record without rewriting original.

- [ ] **PAY-19 · Subscription and public books** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Subscription and public costs are simulated.
  - **Rule** — Version approved dues, grace, proration, arrears, collections, reserve, funding, approvals and aggregated reconciliation.
  - **Check** — A cancelled ride cannot count twice. Public totals match private ledger without rider details.

- [ ] **PAY-20 · Driver net income** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/NAMMA_YATRI_PARITY.md)
  - **Baseline** — Estimates and collections exist. Phase A improves offer display.
  - **Rule** — Separate projections from settled net. Include empty miles, time, operating costs, subscription, app fees, cash, tips and taxes export.
  - **Check** — Statement reconciles a direct ride plus card ride and excludes uncollected tips from paid income.

<a id="dispatch"></a>

## 4. Driver-owned businesses, scheduling and intelligent dispatch

**Business boundary.** Keep business membership, customer relationship, invitation consent, staff role, private notes, rate agreement, booking source and sharing permissions separate from the global rider identity. Test an owner managing 2,000 customers and 13 daily rides. Verify search, pagination, duplicate handling, revocation and an explicit choice to book with that business only.

**Scheduling decision.** Reserve the whole occupied interval including travel to pickup, service, stops and recovery buffer. Lock conflicting driver and vehicle slots at commit. Rank only feasible candidates using pickup lateness, empty miles, wait cost and expected net earnings. Explain why to keep, wait, offer a return leg or release a future job. Require driver acceptance and respect rider fallback restrictions. Keep paired legs separately identifiable.

**Delayed ride test.** A trip due to finish at 1 pm slips 45 minutes. With 20 minutes to reach the next pickup, earliest arrival is 2:05 pm, 35 minutes late for 1:30 pm. Warn both affected parties without disclosing another rider's details. Offer a revised time or eligible replacement for the future ride. Require consent, prevent double assignment and preserve the ongoing trip. If nobody accepts, escalate and display unresolved coverage.

### Driver businesses

- [ ] **BIZ-01 · Signed-in driver business** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/pilot_market.py)
  - **Baseline** — Calendar and private customers are demo-only.
  - **Rule** — Link verified owner, staff permissions, customers, access revocation and calendar to authenticated accounts. Separate each business.
  - **Check** — Two businesses share a rider but cannot view one another’s notes, prices or trips.

- [ ] **BIZ-02 · Customer roster** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_business.py)
  - **Baseline** — Business code and up to 2,000 relationships exist.
  - **Rule** — Consented invite/import, duplicate review, search, tags, last ride, opt-out, access log, export and retention.
  - **Check** — Import 2,000 synthetic customers twice. No duplicates, unsolicited messages or cross-owner leakage.

- [ ] **BIZ-03 · Phone bookings and recurring clients** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_business.py)
  - **Baseline** — Driver proposals currently accept Sedan and catalog points only.
  - **Rule** — Use address points, booking source, verified customer confirmation, fare, payment method, proposal expiry, edits and reminders.
  - **Check** — Two edits arrive out of order. Only latest agreed price can be confirmed.

- [ ] **BIZ-04 · Calendar operations** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_business.py)
  - **Baseline** — Seven-day views, blocks and limits exist.
  - **Rule** — Support recurring exceptions, time off, travel between jobs, shift summary and conflict alerts at 10–13 rides per day.
  - **Check** — Test a 13-trip day, daylight-saving change, last-minute delay and one blocked period on both apps.

- [ ] **BIZ-05 · Partner driver handoff** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_business.py)
  - **Baseline** — Marketplace replacement is not a full private network.
  - **Rule** — Approved partner list, eligibility, passenger consent, payment responsibility, prior-driver cutoff and handoff audit.
  - **Check** — A private customer booking cannot be sent to an unknown partner without consent.

- [ ] **BIZ-06 · Fleet management** · P2 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_business.py)
  - **Baseline** — Individual business is the current unit.
  - **Rule** — Business entity, multiple operators, dispatcher, fleet vehicle assignments, territories and settlement splits.
  - **Check** — A dispatcher can assign within authorized fleet only and cannot change payout details.

- [ ] **BIZ-07 · Staff roles and permissions** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/staff_console.py)
  - **Baseline** — Admin roles exist. Signed-in reviewers require least-privilege checks.
  - **Rule** — Named staff login, MFA, role expiry, separate review and execution, redaction and immutable reasoned audit.
  - **Check** — A support agent cannot approve a vehicle or release funds. Access changes end stale privileges.

- [ ] **BIZ-08 · Operations dashboard** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/staff_console.py)
  - **Baseline** — Overview, search and dispatch exist.
  - **Rule** — Queue by pickup deadline, late ETA, failed charge, no supply, expiring vehicle and incident severity. Include assignment and aging.
  - **Check** — Agent sees all at-risk jobs in order and simultaneous actions cannot overwrite each other.

- [ ] **BIZ-09 · Co-op communication** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_business.py)
  - **Baseline** — No complete announcement and training inbox found.
  - **Rule** — Localized notices, audience, severity, delivery, acknowledgement and expiration.
  - **Check** — A driver sees one relevant policy notice and can retrieve previously acknowledged terms.

- [ ] **BIZ-10 · Co-op governance** · P2 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_business.py)
  - **Baseline** — Public cost view exists. Governance process remains proposed.
  - **Rule** — Membership state, voting eligibility, proposals, quorum, conflicts, reserve decisions, bounty acceptance and publication.
  - **Check** — An eligible member votes once. Published aggregate matches the signed decision.

### Dispatch and schedule conflicts

- [ ] **DSP-01 · Private booking confirmation** · P0 · [Review risk](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_business.py#L386-L398)
  - **Baseline** — Confirmation precedes a conditional bid. No active invitation could leave a confirmed proposal without assignment.
  - **Rule** — Require successful assignment and locked price in the same transaction. Return a recoverable conflict if driver unavailable.
  - **Check** — Block the driver’s calendar after proposal and before rider confirmation. Neither side sees a false booking.

- [ ] **DSP-02 · Calendar buffers** · P0 · [Review risk](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/driver_business.py#L479-L492)
  - **Baseline** — Business calendar uses configurable buffer. Dispatch uses its own turnaround model.
  - **Rule** — Use a shared effective buffer and reposition rule across calendar, invitation, bid, award and reschedule.
  - **Check** — Set a 45-minute buffer. A pickup 25 minutes after drop-off is never shown as feasible.

- [ ] **DSP-03 · Service-specific matching** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — Current filters span multiple modules.
  - **Rule** — Recheck active car, driver eligibility, equipment, payment preference, holds, area, hours and rider exclusions at final award.
  - **Check** — Changing any required attribute after bid invalidates eligibility at checkout.

- [ ] **DSP-04 · Nearby driver ranking** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — Main limits regular invitations to eight per round but scans candidate profiles.
  - **Rule** — Use consented, fresh availability cells and road pickup time. Balance fairness, distance and idle time. Avoid exact locations before award.
  - **Check** — Compare outcomes for 100 eligible drivers. A stale location cannot win on proximity alone.

- [ ] **DSP-05 · Preferred driver fallback** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — First and only policies exist with varying mode behavior.
  - **Rule** — Publish hold duration, countdown, declined and unavailable states. Require consent before widening an owner-only search.
  - **Check** — An owner-only booking cannot silently move to the marketplace after expiry.

- [ ] **DSP-06 · No driver and stalled jobs** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — Retry windows and support states exist.
  - **Rule** — Show next attempt, latest useful retry, alternative class, cancellation, released holds and staffed escalation.
  - **Check** — No supply near pickup produces a rider decision and an operations alert before pickup.

- [ ] **DSP-07 · Delay propagation** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — Adjacent conflict guidance exists.
  - **Rule** — Recompute the full remaining shift including confirmed pickups, breaks, blocks, stops and any affected shared group.
  - **Check** — A 45-minute delay puts the 1:30 pickup at risk. Protect the active ride and refresh every downstream estimate.

- [ ] **DSP-08 · Replacement coverage** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — Current release can leave a ride searching.
  - **Rule** — Offer a reserve-driver handoff before release where feasible, hard deadline, support fallback, consent for material changes and new PIN.
  - **Check** — Two backups accept concurrently. One is assigned, original price remains and no old driver can start.

- [ ] **DSP-09 · Shared ride disruption** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — Shared matching exists. Partial failures need explicit policy.
  - **Rule** — Per-rider consent, maximum detour, safety, party and cargo totals, separate PIN, route revision, fare and no-show allocation.
  - **Check** — One co-rider cancels after the first boards. Remaining rider keeps agreed limits and own receipt.

- [ ] **DSP-10 · Empty-leg economics** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — Return planner and flash pricing exist.
  - **Rule** — Compute deadhead, staging, vehicle cost, paid distance, waiting, expected hourly net and home-by time from road data. Distinguish potential from confirmed.
  - **Check** — Compare leaving now against waiting 60 minutes. Show break-even and decline without penalty.

- [ ] **DSP-11 · Offer expiry and price protection** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — One-off flash discounts exist.
  - **Rule** — Version promotion, route eligibility, funding source, expiry, quantity, price limit and revocation before acceptance.
  - **Check** — Last discounted slot sells once. The locked fare survives reassignment.

- [ ] **DSP-12 · Go-home and on-route mode** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — Airport-focused watch exists.
  - **Rule** — Support city anchors, destination corridor, latest arrival, max added minutes, minimum incremental earnings and opt-out.
  - **Check** — A profitable halfway pickup that misses the driver’s deadline is excluded.

- [ ] **DSP-13 · Zone and shift planning** · P1 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — No complete supply planning board found.
  - **Rule** — Aggregate confirmed bookings by area and time, available vehicle class, uncovered capacity and confidence. Suppress sparse data.
  - **Check** — Planner separates 12 bookings from 5 predicted trips. Drivers cannot identify households.

- [ ] **DSP-14 · Driver work queue** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_market.py)
  - **Baseline** — Incoming bids, assignments and history exist across screens.
  - **Rule** — Unify pending offers, expired bids, upcoming pickups, action deadlines and completed earnings. Clear withdrawn jobs on other devices.
  - **Check** — A withdrawn offer disappears after reload and never appears as an assigned trip.

<a id="production"></a>

## 5. Production database, reliability and real-device testing

**Database proof.** Run migrations against a disposable production-like PostgreSQL copy with synthetic data. Check foreign keys, unique active assignments, prevention of overlapping reservations, monetary constraints and version conflicts. Compare row counts, orphan counts, ledger totals and active bookings before and after migration, restore and rollback. Exercise indexed history with one million rides. Report latency percentiles, throughput and errors against agreed targets.

**Device matrix.** Pair a real iPhone rider with an Android driver, then reverse roles. Record build, OS, device, permissions, battery mode, network and test timestamp. Repeat booking through receipt with foreground, background, locked screen, app restart, denied notifications, lost GPS and Wi-Fi to cellular transitions. Verify large text and screen reader access to confirmation, vehicle details and help. Capture redacted evidence from both ends.

**Recovery test.** Race two drivers for one booking, interrupt the winning response after commit, reconnect and replay. Expect one active assignment, one set of calendar holds and one logical notification. Repeat during capture and refund. Restore a backup, replay pending work and reconcile. Record actual data loss and recovery time. Obtain operations approval for recovery targets, monitoring, rollback ownership and escalation before release.

### Operations and release tests

- [ ] **OPS-01 · Mode and client parity** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/PRODUCTION_ENGINEERING_PLAN.md)
  - **Baseline** — Demo, signed-in pilot, admin, web and phone have different capabilities.
  - **Rule** — Capability matrix by role, mode, platform and contract version. Gate unsupported actions before submit and enforce server-side.
  - **Check** — Signed-in driver never sees a demo-only operation as available. Test upgrade from previous mobile client.

- [ ] **OPS-02 · Production database** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/postgres_reservations.py)
  - **Baseline** — SQLite cache and archive serve pilot. PostgreSQL is an isolated reservation implementation.
  - **Rule** — Prove migration, version checks, constraints, indexed history, safe cutover and rollback across all linked entities.
  - **Check** — Race two assignments, restart mid-command and recover both legs with one receipt and correct ledger.

- [ ] **OPS-03 · Retry consistency** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/PRODUCTION_ENGINEERING_PLAN.md)
  - **Baseline** — Request keys and versions exist with differing handlers.
  - **Rule** — Scope to user and operation, compare payload, persist outcome, reject changed input, document retention and replay after archive.
  - **Check** — Double tap, lost response, retry on another device and altered amount cannot duplicate a booking or payment.

- [ ] **OPS-04 · Archive reconciliation** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/backend/community_store.py)
  - **Baseline** — History uses live and archived records.
  - **Rule** — Prove tips, direct balances, disputes, package credits, case references and booking keys survive restore and rearchive.
  - **Check** — Reopen a 60-day ride, refund it, restart and compare statement, receipt and public totals.

- [ ] **OPS-05 · Durable notifications** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/PRODUCTION_ENGINEERING_PLAN.md)
  - **Baseline** — Pilot notices and outbox exist.
  - **Rule** — Atomic event with booking change, retry lease, deduplication, dead-letter queue, delivery history and replay tooling.
  - **Check** — A crash after commit still delivers one valid replacement notice. Obsolete ETA events expire.

- [ ] **OPS-06 · Privacy and retention** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/PRODUCTION_ENGINEERING_PLAN.md)
  - **Baseline** — Synthetic workflows handle sensitive location, identity and contact fields.
  - **Rule** — Field inventory, purpose, consent version, retention, deletion, encryption, redaction and access reviews for live data and backups.
  - **Check** — Precise GPS, identity images and contact details stay out of routine logs and public reports.

- [ ] **OPS-07 · Fraud review** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/PRODUCTION_ENGINEERING_PLAN.md)
  - **Baseline** — Some fare and safety holds exist.
  - **Rule** — Review account duplication, identity changes, self-bookings, repeated chargebacks and suspicious payouts with reasons and appeal.
  - **Check** — Risk flags create an auditable review. Automated scores alone cannot permanently exclude a driver.

- [ ] **OPS-08 · Outage and disaster recovery** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/PRODUCTION_ENGINEERING_PLAN.md)
  - **Baseline** — Local restart evidence covers a subset.
  - **Rule** — Backup and restore drills, recovery targets, continuity roster, manual dispatch, emergency fallback and reconciliation.
  - **Check** — Simulated outage during a ride preserves driver identity and produces no duplicate charges on recovery.

- [ ] **OPS-09 · Capacity and monitoring** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/PRODUCTION_ENGINEERING_PLAN.md)
  - **Baseline** — Archive benchmark is local. No full production load evidence.
  - **Rule** — Measure peak bookings, active riders, dispatch latency percentiles, queue age, provider outages, location update load and cost per ride.
  - **Check** — Run target load plus burst. Report p95/p99 and failed requests separately from archive count.

- [ ] **OPS-10 · App freshness and battery** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/PRODUCTION_ENGINEERING_PLAN.md)
  - **Baseline** — Several screens rely on foreground polling.
  - **Rule** — Use change tokens, backoff, reconnect, push when appropriate and visible last sync. Bound concurrent requests.
  - **Check** — Offline phone reconnects to latest state without old buttons or duplicate command execution.

- [ ] **OPS-11 · Accessibility and localization** · P1 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/PRODUCTION_ENGINEERING_PLAN.md)
  - **Baseline** — English and Spanish support exist.
  - **Rule** — Screen reader names, contrast, large type, reduced motion, non-map alternatives, localized errors, units, time zones and currencies.
  - **Check** — Complete request, mismatch report, PIN and receipt in both languages with large text and a screen reader.

- [ ] **OPS-12 · Release validation** · P0 · [Partial](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/PRODUCTION_ENGINEERING_PLAN.md)
  - **Baseline** — Browser and automated checks cover selected journeys.
  - **Rule** — Test physical iOS and Android devices together, backgrounding, denied location, network loss, app updates, rollback and staff escalation.
  - **Check** — Two phones complete a signed-in ride and a delayed replacement from quote to reconciled receipt.

- [ ] **OPS-13 · Operating readiness** · P0 · [Gap](https://github.com/kumarvvin/RideGuru/blob/bafa8396a2b31627f8c179cc60f4b4caf7a1d0d3/docs/PRODUCTION_ENGINEERING_PLAN.md)
  - **Baseline** — Test software has no demonstrated live operating approval.
  - **Rule** — Track service region, permits, insurance, driver screening policy, incident coverage, provider contracts, reviewer, expiry and launch decision.
  - **Check** — No service area accepts live bookings until the responsible owner verifies all applicable gates.

## Decisions to record before sign-off

| Decision owner | Resolve before enabling the affected workflow |
| --- | --- |
| Operations and compliance | Approved verification sources, document alternatives, validity windows, appeal handling, retention and service eligibility by market |
| Rider and driver product leads | Arrival radius, grace period, wait rate, one-hour cancellation boundary, flight exceptions, preferred-driver timeout and rescheduling consent |
| Finance | Tip minimum, precision, fee payer and rounding, refund allocation, dispute holds and payout timing |
| Business operations | Private booking fallback, turnaround buffers, paired-trip discounts and compensation when a leg fails |
| Engineering and operations | Supported devices, test load, latency limits, notification timing, recovery targets and rollback criteria |

Record each decision with approver, scope, effective date and policy version. Conclude the review with counts by verdict, unresolved P0 IDs, blocked evidence and recommended next steps for each workflow. Do not claim readiness for a workflow with an unresolved P0.
