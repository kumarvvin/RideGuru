# v0.10 — authenticated first-ride pilot (draft)

Proposal #12; stacked on v0.9 pickup safety. AGPL-3.0-only. Local synthetic
workflow; no live operation, cloud spend, external API billing or policy
approval. See [test guide](FIRST_RIDE_READY.md).

## Upstream implementation references

Reviewed actual Namma Yatri repository at
[37680c20dc90fdb775c93dfea6fa1d3df87b2433](https://github.com/nammayatri/nammayatri/tree/37680c20dc90fdb775c93dfea6fa1d3df87b2433).
The existing RideGuru Python code is retained for this slice so contributors
can run it without the Haskell/Beckn deployment stack. These are design
references; no upstream source copied, and no claim of Beckn conformance.

| Reviewed code / design | Local adaptation | Gap |
|---|---|---|
| Rider `Backend/app/rider-platform/rider-app/Main/src/Domain/Action/UI/Registration.hs`, `Confirm.hs` | Independent registration, session identity and checked-out locked quote | actual identity/OTP, recovery and payment instrument |
| Driver `Backend/app/provider-platform/dynamic-offer-driver-app/Main/src/Domain/Action/UI/DriverOnboardingV2.hs` | Independent synthetic onboarding review, eligibility and availability | real checks, renewals, document storage |
| Rider `RidePayment.hs`, `Invoice.hs`; driver `Ride/EndRide.hs`, `Payout.hs` under the same respective UI directories | checkout auth/capture atomically coupled to the ride, payer receipt, driver payable, payout, reversal | provider orders/events and reconciliation with real settlements |
| Namma Yatri rider/provider architecture docs, Rust location tracking service | separate volatile GPS adapter; assignment scope, freshness and consent | Redis/Valkey-backed multi-node service, scalable ingestion, precise map/geofence |
| Namma Yatri routing architecture (OSRM with fallback) | optional local OSRM preview, labeled modeled estimates on outage | exact addresses, route matrix, real traffic and navigation |

Also reviewed:
- [Stripe accept-a-payment Python sample](https://github.com/stripe-samples/accept-a-payment/blob/7cc83fa256a2cb5199b51ab70b9caa4079f7b5a9/custom-payment-flow/server/python/server.py):
  payment intent lifecycle and signed webhook validation patterns. **No Stripe
  SDK or provider adapter added.**
- [Formance Ledger](https://github.com/formancehq/ledger/tree/9a9b2ed25ed2db1238c28dcb7f9518fe1fa45756):
  transaction/posting model as reference for balanced integer-cent entries,
  not incorporated as a dependency.

## What this increment proves

- Server-derived roles, scrypt credentials, digest-only session storage,
  bounded login attempts, expiry, synthetic document approval.
- Locked price and atomic simulated payment, cancellation void, receipt,
  actual completing-driver payable, review-held refund, reversal, payout
  and replay-safe entries. No real card, processor, invoice compliance or
  tax/compensation policy. Post-payout reversal requires manual reconciliation.
- Transactional SQLite, distinct DB modes, test isolation, scoped ephemeral
  location and no precise GPS in database/audit. OSRM response validation and
  fallback tested against a synthetic local HTTP endpoint, not actual OSRM.
- 83 community unit/integration tests pass. Three actual loopback HTTP
  smoke tests pass, including first-ride completion with simulated payment
  and restart. JS parses. Browser interaction/device GPS, live routing,
  system-scale/security audits and commercial operation not verified.

Rollback is data-backup and restore to a separate compatible synthetic database;
do not downgrade a schema 3 DB in place. No changes to production or main.
