# Release 0.6.0 — 2026-12-16

## Implemented (synthetic only)

| Requirement | Evidence |
|---|---|
| ECO-01/02/04 | Driver-entered independent cents quote, zero commission, itemized cost/fee estimates, locked price and full driver fare; deterministic fee rounding |
| BID-01/02 | Coarse hour, zone, direction, passenger/bag counts and route estimates; driver-specific opaque invite; no other driver quotes or rider identity; passenger compares offers |
| BID-03 | Illustrative low-price review hold, separate reviewer role and reason; low price is not automatic rejection |
| BID-06 | In-process atomic acceptance, idempotent request and offer, single assignment; schedule conflict blocked |
| SAFE-01 | Fail-closed synthetic profile gate at invitation, bidding and acceptance; unverified test driver excluded |
| ARCH-02 | Separate community local server and module; legacy AWS path unchanged and disallowed for this release |

## Verification

- New unit suite: **15/15 passed**.
- HTTP smoke: passed, including HTML delivery, request → private $1 bid → invisible/blocked → reviewer approval → offer acceptance → isolated assignment, zero commission and exact payout.
- Python compile and JavaScript syntax check: passed.
- Historical suite: 86/87 completed successfully; one AWS DynamoDB serialization test errored before execution because boto3 is absent in this environment. Full combined run therefore **101 passed, 1 dependency error**.
- Browser end-to-end attempt blocked: Chromium executable is missing from this environment. No rendered visual or browser-interaction verification claim. HTTP smoke does not test browser UI.
- No deployment, no real transactions, no external APIs, no online security or production concurrency claims.

## Known gaps

All state in memory, single process. No real login, secure deployment, durable transaction store,
payment authorizations, tax handling, sponsor funding, actual fee schedule, live flight data,
exact location, safety staffing, driver background verification, trip PIN, cancellation / release,
return pairing of accepted bids, notification, accessibility transport, formal appeals, governance
voting or paid contributor marketplace. Only SEDAN routes in supplied synthetic route table.
Invitations expire after ten minutes and are not automatically redispatched; only two demo-approved
drivers are invited. The small-dollar review threshold, sample profiles and registered user roles
are demonstration inputs, not approved policy. No shared or premium rides in this increment.
Do not expose localhost demo via a public proxy. No legal or regulatory approvals represented.

The old v0.5 route, pricing, scheduling, service packages and AWS template remain for regression
and re-use after review. Legacy commission calculations are not called for community quotes;
legacy cloud deployment is NOT the new community app. This release was initially published under MIT. The current repository uses AGPL-3.0-only; see [license history](../LICENSE-HISTORY.md). The original private planning documents are not included.
