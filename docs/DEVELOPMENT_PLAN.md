# Incremental development plan (living backlog)

Guiding documents: AeroRide master v5.0 §§61–74 and Open Enterprise Charter v1.0. Preserve v4
requirements where not superseded. Each release has tests, release scope, limitations and next gates.
No real passenger data, charge, registration, permit claim, cloud spend or commercial service until authorized.

| Increment | Scope | Entry/exit |
|---|---|---|
| 0.6 | Local community quote / bid / review / assignment | Synthetic flow and permissions; HTTP/unit verification |
| 0.7 | Recovery and scheduling | Driver release before pickup, passenger cancellation, re-offer/backup with locked fare and reason, delayed flight/airport buffer, two-way matching; race/expiry/no-show tests |
| 0.8 | Persistent state and dispatch | Durable store transactions, scoped indexed invites, consented availability, per-resource authorization, idempotent event/outbox, migration, compensation/cancellation accounting |
| 0.9 | Community work and governance | Member verification simulation, versioned proposals, one vote, independent task review, funded deliverables, ledger and approvals, mandate expiry, private ballots; no real money |
| 0.10 | Passenger/driver safety and incident handling | PIN, controlled location/status, duty/fallback workflows, evidence isolation, complaints/appeals, accessibility and coverage loss |
| 0.11 | Production app foundations | Mobile/operations interfaces, flight/route/payment verification adapter mocks; cloud ownership, IAM/OIDC, staging, budget and security review |
| Pilot gate | Real operations only after written approval | Operator, permit(s), insurance, staffing, labor classification, tax, pricing/antitrust, provider contracts, security testing, emergency drills, reserve/funding and community ratification |

User input needed only at decision gates: restricted repository access, dedicated AWS account
and budget confirmation, legal/operator/insurance decisions, review of UX and pricing scenarios.
Development defaults: Houston airport-only, synthetic data, no unsolicited spending, no paid
API, no public service deployment before safety, governance and operating gates. Current public source is AGPL-3.0-only.

Cross-cutting development control: [AI-enabled development governance](AI_DEVELOPMENT_GOVERNANCE.md) is an advisory foundation, with enforced independent review, evaluated model agents and protected deployment to follow.

Reference baseline: [Namma Yatri, Colorado DCC and Vision 2030 review](MOBILITY_REFERENCE_REVIEW.md). For each increment, review upstream module(s), state transitions and failure handling, document deliberate differences and record test evidence against the REF capability IDs. Preserve independent review. P0 capability gaps must be closed or explicitly excluded from the approved pilot scope, with safety and regulatory gates non-waivable.
