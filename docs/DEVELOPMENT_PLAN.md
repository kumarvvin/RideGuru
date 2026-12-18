# Incremental development plan (living backlog)

Guiding documents: master requirements v5.0 §§61–74 and Open Enterprise Charter v1.0. Preserve v4
requirements where not superseded. Each release has tests, release scope, limitations and next gates.
No real passenger data, charge, registration, permit claim, cloud spend or commercial service until authorized.

| Increment | Scope | Entry/exit |
|---|---|---|
| 0.6 | Local community quote / bid / review / assignment | Synthetic flow and permissions; HTTP/unit verification |
| 0.7 | Recovery and scheduling | Driver release before pickup, passenger cancellation, re-offer/backup with locked fare and reason, delayed flight/airport buffer, two-way matching; race/expiry/no-show tests |
| 0.8 | Persistent state and dispatch | Durable store transactions, scoped indexed invites, consented availability, per-resource authorization, idempotent event/outbox, migration, compensation/cancellation accounting |
| 0.9 | Pickup safety and coordination | Expiring PIN, approach/arrival, consented status, safety-case simulation, completed history |
| 0.10 | Authenticated first-ride pilot (local synthetic) | Test accounts, independent synthetic onboarding, checkout/capture, receipt, refund, payout, scoped location and optional local routing preview; no actual providers |
| 0.11 | Route-aware return advisory and offline optimization | Optional local OSRM table, H3 metadata, incremental economics, offline exact/OR-Tools benchmark, no automatic assignments |
| 0.12–0.16 | Functional core and synthetic evidence | See the [functional completeness register](FUNCTIONAL_COMPLETENESS.md) |
| P1–P5 | Production database, security, payments, continuity and operations | [Production engineering plan](PRODUCTION_ENGINEERING_PLAN.md); defer nonessential scope, preserve requirements, verify each stage independently |
| Pilot gate | Real operations only after written approval | Operator, permit(s), insurance, staffing, labor classification, tax, pricing/antitrust, provider contracts, security testing, emergency drills, reserve/funding and community ratification |

User input needed only at decision gates: restricted repository access, dedicated AWS account
and budget confirmation, legal/operator/insurance decisions, review of UX and pricing scenarios.
Development defaults: Houston airport transfers as the first implementation, synthetic data, no unsolicited spending, no paid
API, no public service deployment before safety, governance and operating gates. Current public source is AGPL-3.0-only.

Cross-cutting development control: [AI-enabled development governance](AI_DEVELOPMENT_GOVERNANCE.md) is an advisory foundation, with enforced independent review, evaluated model agents and protected deployment to follow.

Current production-first sequence: [PRODUCTION_ENGINEERING_PLAN.md](PRODUCTION_ENGINEERING_PLAN.md). [FUNCTIONAL_COMPLETENESS.md](FUNCTIONAL_COMPLETENESS.md) retains all feature requirements. Paid infrastructure and commercial pilot remain gated.

Reference baseline: [Namma Yatri, Colorado DCC and Vision 2030 review](MOBILITY_REFERENCE_REVIEW.md). For each increment, review upstream module(s), state transitions and failure handling, document deliberate differences and record test evidence against the REF capability IDs. Preserve independent review. P0 capability gaps must be closed or explicitly excluded from the approved pilot scope, with safety and regulatory gates non-waivable.
