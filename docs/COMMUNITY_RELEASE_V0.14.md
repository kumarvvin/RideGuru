# v0.14 — Private feedback and trip support

Implements proposal #18 on v0.13 safety continuity. RideGuru is a general-purpose mobility platform with Houston airport transfers as its first implementation and an internal return-trip optimizer. General ride inventory, live operations and external contact remain disabled. This is an independently reviewable draft, not approval to operate.

## Workflows

| Scenario | Behavior |
|---|---|
| Completed ride | Each actual participant may give one integer 1–5 rating and up to three optional structured positive tags. Own rating only; authorized reviewer can inspect both sides. No public rating, user ranking, pay change, sanction or feedback to the counterpart. |
| Booking, payment, service or accessibility issue | Participant opens one private case per ride/category. Reviewer acknowledges then resolves with a controlled outcome; reporter can withdraw an open case or reopen a resolved case once. All state decisions are versioned and audited. A referral outcome is recorded only; it does not execute a refund, payout, cancellation or dispatch action. |
| Former assigned driver after release or cancellation | Private support for their recorded former assignment (reference only), never replacement-driver details, passenger itinerary, feedback or item access. Existing released/accepted-cancelled records are recognized; for a new cancelled replacement assignment, the original driver grant is captured atomically. Older cancelled replacement assignments missing historical evidence remain inaccessible rather than guessed. |
| Passenger lost item / driver found item | Only actual completing participants can open a case. Item category is private by default. Reporter can opt in to disclose the coarse category to that ride's other participant. The counterpart may submit/change a possible-match, no-match or unsure response. No phone, address, precise location, text, photos, or handoff/payment instructions. |
| Item privacy | Sharing stops on reporter revocation, resolution, withdrawal or seven days after creation, whichever comes first. Reopen does not restore consent; explicit consent is required and the original deadline still applies. Previous structured responses may remain visible to the reporter/reviewer. After loss of access, even idempotent counterpart action replays are rejected. No actual lost-property handoff or notification service. |
| Complaint vs safety emergency | Support is separate from existing safety cases and does not alter eligibility, financials, trip state or safety restrictions. Existing safety path and emergency notice remain visible; no real responder is contacted. |

The seven-day sharing window and single reopen are pilot defaults, not final operational policy. Actual support staffing, independent appeal review, evidence intake, masked contact, lost-property chain-of-custody, notifications, retention/deletion rules and complaint service levels require further design and approval.

## Architecture and controls

Original AGPL Python implementation: `backend/pilot_support.py`. Existing authenticated pilot session and SQLite serialized transaction cover authorization, duplicate detection, optimistic versions, idempotency, records and audit/outbox. Explicit field allowlists reject arbitrary payload text and PII. Case list omits account IDs; former driver support list contains only previously known ride IDs. Caps: 200 feedback records, 300 support cases, existing 2,000 action-key limit; synthetic only. Reviewer role is locally bootstrapped. No raw rating in ride, offer, driver profile, finance or public data.

New scoped API:
- `GET /feedback` (own feedback; reviewer service-review list), `POST /requests/{ride}/feedback` (participant).
- `POST /requests/{ride}/support`, `GET /support-cases` (reporter, consented counterpart or reviewer), `GET /support-prior-rides` (driver).
- `POST /support-cases/{case}/decision` (reviewer), `reopen`, `withdraw`, `share` (reporter), `respond` (consented counterpart).
- All writes require request ID; all case updates require expected version. The authorization check precedes idempotency replay. Ordinary cases never expose counterpart report data.

Pilot schema v3 → v4 is an additive entity-bucket change verified against the stored mode; the legacy demo stays at v3. New feedback/support indexes reuse existing owner/ride indexes; actual reads still use the current bounded SQLite model. Old pilot v3 builds reject v4. For rollback: stop server, preserve private synthetic audit/database, restore pre-upgrade snapshot with previous build. Do not manually downgrade schema or discard new cases to run old code.

## Reference traceability

Reviewed pinned Namma Yatri sources, commit `37680c20dc90fdb775c93dfea6fa1d3df87b2433`:
- [Rider Feedback.hs](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/Backend/app/rider-platform/rider-app/Main/src/Domain/Action/UI/Feedback.hs) — completed ride requirement, 1–5 rating, question-based feedback and distinct ticket integration.
- [Provider Rating.hs](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/Backend/app/provider-platform/dynamic-offer-driver-app/Main/src/Domain/Action/UI/Rating.hs) — rating bounds and completed trip validation.
- [Ride lifecycle](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/docs/backend/06-ride-flow.md), DCC manual workflow references in [mobility reference register](MOBILITY_REFERENCE_REVIEW.md), REF-16 and REF-13. Use the workflow evidence rather than importing Haskell, proprietary APIs, or the source's personally identifying fields. The pilot retains private ratings and separate case handling.

## Verification

Run the complete test suite and HTTP smoke scripts, including the added completed-trip rating, support/reopen, item response/withdrawal and restart tests in `pilot_first_ride_smoke.py`. Tests cover role/ownership, exact fields, malformed ratings, concurrency, idempotency, schema migration, former assignment scope, share expiry and revoked replay, and no financial/safety effects. `review_browser_smoke.py` exercises actual Chromium UI registration, booking, safety review, pickup PIN, completion, feedback and item/support controls (no security-policy relaxation), plus mobile overflow checks.

No new installed runtime dependency, paid service, deployment, or real transaction. Scalability remains gated by the v0.12 review; growth requires durable indexed queries, production data retention, independent security and operating approvals.
