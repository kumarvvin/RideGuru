# v0.3 — pricing and driver eligibility sandbox

Inherited v0.2 booking, schedule reservations, package acceptance, cancellation, AWS SAM and budget scripts. New pricing engine, server-calculated quotes, hypothetical pair/flash/pool/flex options, fare breakdown web interface and strict-mode eligibility evaluator/acceptance guard. Local automated tests only; no AWS/GitHub setup. See PRICING_AND_ELIGIBILITY.md for assumptions, gaps and source links. No production rides, merchant orders, payments, native apps, verification or Bedrock calls. AWS template validation and cloud smoke unverified. Old synthetic identities remain permitted only in sandbox mode. No claim of legal compliance or actual driver economics. Real matching discounts, full routing, driver profiles and dispatch rechecks are pending. Original requirements retained.

## v0.4 return journey advisory
Local API and driver UI for IAH corridor full/partial return choices, empty baseline, time-adjusted economics, assignment status and schedule checks; synthetic Galveston and intermediate routes. Marginal discount preview function tested but not connected to booking. Live routing, interest subscriptions, offer reservation and predictive demand remain pending. AWS deployment not validated.

## v0.5
- Implemented package policy, quote pricing, capacity/class validation, additional schedule reservation, immutable quote/booking metadata and web selection.
- 87 local unit tests pass (77 existing + 10 new). Compile and JS syntax checks pass.
- Pending actual business profile, employer approval, rewards and gift-card ledger, flexible cancellation, concierge fulfillment, live flight data, actual ticketed data, cloud deployment and GitHub.
