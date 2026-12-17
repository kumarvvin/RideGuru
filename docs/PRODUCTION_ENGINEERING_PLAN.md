# RideGuru — production engineering plan

**Decision:** the next development cycle prioritizes core transactional integrity,
security, payments and operational readiness. RideGuru is a general-purpose mobility
platform; Houston airport transfers are the first supported use case. New ride
types, concierge, rewards and marketplace expansion remain deferred, not deleted
from requirements. This plan is not a certification or launch authorization.

## Baseline and target architecture

The v0.16 loopback pilot uses synthetic actors, flight observations, eligibility,
payment outcomes and locations. SQLiteMarket serializes writes, materializes
entity maps and saves changes; its 100-request cap and whole-state access pattern
are not a scalable transactional database. The local account and finance modules
prove workflows, not production authentication or settlement. Independent
reference: the [Namma Yatri parity register](MOBILITY_REFERENCE_REVIEW.md);
adopt its observable workflows, not unrelated stack complexity.

Start with an inspectable modular service, stateless HTTP/API workers,
PostgreSQL as the durable system of record, a transactional outbox with retryable
workers, and optional Redis-compatible ephemeral location/availability caching.
Redis must never be authoritative for money, ride ownership, driver eligibility or
an assignment. A cache outage must not create double bookings or permit unsafe
starts. Retain local routing/provider adapters; evaluate PostGIS and OSRM with
measured Houston routes. No public map API usage at scale without applicable data
licenses and terms. Separate analytical exports from operational database queries;
never export identifiable GPS trails to an open dashboard. No service split,
Kubernetes, Kafka or paid AI required until measurements justify it.

## Delivery gates (proposed, not completed)

| Increment | Scope | Required evidence before moving forward |
|---|---|---|
| P1 — database | PostgreSQL migrations, normalized schema, durable commands, indexed read models, assignment and finance invariants | Run the complete same domain contract against PostgreSQL in CI; transaction races, migration and crash/restart results; no production switch before parity |
| P2 — secure staging | Identity adapter, role/resource authorization, MFA, privacy, abuse protection, incident audit | Negative cross-account and role tests, threat model, dependency/secret scans, token validation, revocation, recovery and independent security review |
| P3 — payments | Provider sandbox, payment intents, signed webhooks, idempotent ledger, deposit/capture, refunds, disputes and payout reconciliation | Sandbox events and failure/replay tests, balanced ledger, zero unexplained reconciliation differences, review of funds flow and policies |
| P4 — service continuity | Verified eligibility and expiry, route/traffic/flight adapters, reliable reminders, mobile device behavior, backup dispatch, recovery drills | End-to-end real-device staging with synthetic data, outage, flight-delay, breakdown, no-show, reassignment and incident drills |
| P5 — operational readiness | Private deployment, monitored SLOs, restore, capacity, policy/support, licensed insured operator | Signed operational and independent technical gates, recorded runbooks, measured cloud/operating costs and approved limited pilot plan |
| P6 — restricted pilot | First legally operated paid ride only after P1–P5, then controlled cohort | Verified rider and driver, real payment and receipt, assigned vehicle/PIN, completion and settlement, on-call support, review every exception; stop if any critical gate fails |

Every increment needs a specific governed proposal, independent scope decision,
qualified PR review, CI evidence and explicit release approval. AI advisory
review supports people rather than authorizing scope, expenditures, sanctions
or releases. Keep the existing synthetic runtime usable while replacing its
storage; do not let roadmap scope silently expand.

## P1: database implementation

P1a development draft: [normalized reservation storage and integration tests](POSTGRES_RESERVATION_FOUNDATION.md). Not connected to the pilot; subsequent P1 steps and actual database CI evidence remain gates.

1. Introduce repository/unit-of-work contracts for transactional command handlers,
   not a PostgreSQL clone of the SQLite entity-map blob. Specify tables for
   principals/roles, verified driver and vehicle evidence references and expiry,
   addresses/itinerary (service type, stops, time windows, party/vehicle needs),
   quotes, invitations, offers, assignments, ride state/version/history,
   readiness/flight references, eligibility/holds, schedules, support cases,
   financial accounts/entries, payment references, idempotency records and outbox.
   Use bigint cents/currency, UTC timestamps with original local timezone where
   needed, immutable IDs, typed status and explicit foreign keys. Data model must
   allow additional ride categories without enabling them prematurely.
2. Encode uniqueness and integrity at the storage boundary: one current assignment
   per ride, driver time-window conflicts prevented by exclusion constraint or
   per-driver transactional locking; offer expiry/selection and eligibility
   checked within the transaction; one active valid authorization per booking,
   balanced immutable ledger postings and no unfunded payout. Use deterministic
   lock ordering, optimistic version conditions and bounded retry for serialization
   conflicts. Use scoped uniqueness on actor, command, idempotency key; same key
   and different payload fails rather than repeats a money/booking action.
3. Persist state changes, audit and outbox in the same transaction. Workers claim
   bounded batches, retry with backoff, quarantine poison messages, deduplicate
   externally visible actions, and record delivery outcome. No network call inside
   a database transaction. A late provider event must not resurrect a canceled ride.
4. Add indexes on rider/driver/time/status, upcoming availability, offers by ride,
   ledger reference, outbox retry time; cursor pagination for history. Avoid
   unbounded table scans and N+1 calls. Separate short-retention live telemetry
   from the booking ledger. Evaluate partitioning by measurement, not by fashion.
5. Versioned forward migrations, schema compatibility tests, staged migration on
   copies of synthetic test data, verified rollback/restore and checksum counts of
   rides and ledger balances. No automatic import of actual personal data. Keep
   SQLite as an explicitly synthetic fallback only; both adapters must exercise
   the same authorization and command tests, including two competing accepts,
   two overlapping assignments, release vs start, cancellation vs capture,
   webhook replay, event delivery crash, payout vs refund, and process interruption.

### Initial performance and durability acceptance criteria

Proposed validation workload, not a capacity claim: seed one million historical
rides plus 10,000 synthetic upcoming rides and realistic related events, demonstrate
indexed paged history and dispatch lookups while processing concurrent writes.
Measure p50/p95/p99, throughput, error rate, database locks, CPU/RAM, storage,
backlog and connection pool saturation. Start with 100 concurrent clients,
50 mixed API requests/sec for 30 minutes and a burst at 2x; target p95 under
500 ms for local transactional APIs and less than 1% unexpected errors (exclude
intentional validation) with zero broken assignment/ledger invariants; measure
provider-dependent calls separately. Revisit capacity using expected geography
and observed pilot traffic, not synthetic counts alone. GPS target initially
1,000 simulated drivers with updates every 5 seconds; freshness/expiry and access
restrictions under load, no raw telemetry in general ride history.

Test point-in-time restore and application restart, exercise outbox redelivery,
connection failure and rollback. Initial proposed recovery objectives: RPO <= 5
minutes for non-confirmed metadata and RTO <= 60 minutes for supported outages;
for confirmed rides and financial records verify reconciliation and no unexplained
loss/duplication, not blind retry. Availability target 99.9% after real deployment
and measurement. Publish actual results, including failures and workload/hardware.
These numbers are initial engineering targets, not production promises.

## P2: security baseline

- A managed OIDC-compatible identity provider is preferred; AWS Cognito is a
  candidate, with local isolated integration test identities. Validate token issuer,
  audience/client, expiry, use, signature, revocation/session policy and scope
  on the server. Never trust browser-selected user or role. Require MFA for
  operations, finance, reviewers and administrators; evaluate risk-based rider
  and driver authentication and accessible account recovery. Do not expose local
  demo endpoints to external users.
- RBAC plus resource-level authorization: passengers only their rides, drivers
  only scoped offers/assigned itinerary details, reviewers only their duties,
  finance only required records. Split eligibility, incident, and payout review.
  Internal service accounts and provider credentials are least privilege. Enforce
  rate limits, login/OTP abuse protections, output encoding, input bounds, TLS,
  encryption of database/backups, secret rotation and secure cookie/token policy.
- Threat model includes compromised driver/rider account, low-price bait,
  stalker/location abuse, fraudulent verification, pickup impersonation, GPS
  spoofing, support insider, payment fraud and contributor supply-chain attacks.
  Keep pickup PIN, location opt-in/expiry/revocation, identity/plate comparison
  and incident restrictions fail-closed. Do not reveal precise pickup addresses to
  all bidders. Minimize verification records and prefer provider evidence references.
  Retention/delete/export policy reviewed for applicable legal holds; no sensitive
  payloads or secrets in public issues, logs, dashboards or CI. Audit privileged
  access and financial/safety changes with redaction and controlled retention.
- Protected review/release workflow, reproducible artifacts, pinned dependencies,
  dependency/image scanning, secrets scans, independent penetration testing before
  external operation; incident triage, revocation and rollback drills. Production
  access is named, revocable, audited and never provided to all contributors.

## P3: real payment integration — sandbox first

Evaluate Stripe Connect or an equivalent marketplace provider, subject to operator,
supported account model, funds flow, eligibility, tax, pricing/consumer rules and
actual fees. Use hosted/tokenized checkout; never store raw card or CVV. Record
amount, currency, provider IDs and signed event receipt independently of UI.
Client redirects are not payment proof. Webhook signature verification uses the
raw request body; enforce uniqueness of provider event and business transition;
handle out-of-order events, re-fetch provider state on uncertainty, quarantine
unmatched amounts/currencies/accounts.

- Preserve the fare accepted by rider and driver; store quote, driver amount,
  itemized lawful charges and cancellation policy version, including fees/waivers.
  Reserve eligible assignment with bounded expiry; initiate payment outside the
  transaction; on verified authorization recheck ride/version/driver eligibility
  and atomically confirm, or void authorization if no longer assignable.
- Capture according to the approved timing/policy and provider authorization
  validity; scheduled rides may require a fresh authorized payment. A failure
  leaves an explicit payment exception, not duplicate charge or forced ride.
  Completion issues an accurate receipt, not an assertion that unsettled funds
  reached the driver.
- Reassignment preserves locked customer fare and authorization where valid.
  Flight disruption, cancellation, no-show, provider failure, partial/full
  refund, chargeback, payout failure and payment reversal use explicit transitions
  and compensating ledger entries. Within-one-hour fee remains unactivated until
  disclosed lawful policy, waiver, driver compensation and dispute rules approved.
  Prevent payout during refund/dispute holds; manage negative balances/reserves
  and authorized adjustments under actual provider terms. Reconcile daily
  provider/ledger/settlement totals with an auditable exception queue; no
  unresolved discrepancy or unexplained payout.
- Test provider sandbox fixtures plus adapter error simulation for expired holds,
  timeouts, duplicate and forged webhooks, multiple callbacks, refund after
  payout, chargeback and retries. No live credentials, charges, withdrawals or
  real bank data until independently approved. No assumed commission, corporate
  rebate or fee schedule; separately approve transparent sustainable cost recovery.

## P4/P5: operations and actual first ride

An open-source license and community model do not authorize transportation.
Confirm applicable Texas TNC requirements, airport operating authority for
IAH/HOU, driver and vehicle eligibility, coverage for relevant operating periods,
screening/renewal, disability and nondiscrimination duties, mandatory training,
tax/receipting, privacy, insurance/claims and actual contracting arrangements.
A qualified and legally accountable operator must be identified before on-road
pilot. Human duty roles for dispatch/backup, safety response, verification,
finance and technical on-call may be community governed; assigned, trained,
funded and reachable during all operations. Establish independent escalation and
appeal, emergency instructions (call 911 in an emergency), incident recording,
regulator/insurer reporting where required, rider communication and documented
stop criteria. Critical safety or identity mismatch, unverified coverage,
unreconciled payments, systemic missed pickups or unauthorized PII exposure
trigger service hold and human review.

Verify permitted curb/staging and terminal pickup guidance, device navigation,
traffic and flight data, GPS consent, pickup/release, alternate eligible drivers,
real notification delivery, accessibility, support escalation and contingency in
staging. A delayed ride must not be paired at the cost of a confirmed pickup.
Use actual booked-trip observations with consent/minimization in offline shadow
validation (see [impact decision gate](PRODUCTIZATION_GATE.md)). No actual ride
allocation from the synthetic demo. Restricted live pilot only after written
authority, insurance, support coverage, emergency and recovery drills, operational
funding, provider contracts and explicitly approved fee and cancellation policies.

## Infrastructure and spending

Local PostgreSQL container/test service, synthetic provider fixtures and CI first;
no cloud deployment or paid API needed to start. Evaluate portable Docker-based
staging and AWS RDS PostgreSQL, private-network compute, encrypted object storage,
managed identity, TLS, secrets and backups. Separate dev/staging/production
accounts or isolation boundaries, infrastructure as code, least-privilege short-lived
roles, environment approval, automated test reports, health checks, redacted
metrics/logs, alerting and rollback. Use capacity tests to choose hosting rather
than assuming AWS or bare metal is cheapest. The existing $100/month development
budget is a ceiling for explicit approvals, not proof of production affordability.
Use budget alerts, resource limits, documented estimates and manual approval
before deploying anything billable. Existing AWS stack/budget names and
environment variables remain stable compatibility identifiers until an intentional
migration is planned. No resources are created by this plan.

## What is needed from the project owner

Nothing additional for P1 local development and CI. When we reach the gated
external integrations: dedicated development AWS account/least-privilege role
(or compatible hosting decision), payment-provider sandbox and choice of legal
operator/funds flow, confirmed insurance/permit path and duty coverage, authorized
minimized trip sample for measuring benefit. Never send passwords, keys, raw
rider data or live bank details in GitHub/chat. Independently review cost,
security, safety, finance and production decisions; no self-approval.

## Primary implementation/operating references

- PostgreSQL constraints and locking: https://www.postgresql.org/docs/current/ddl-constraints.html
  and https://www.postgresql.org/docs/current/explicit-locking.html
- AWS RDS backup/restore: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_PIT.html
- AWS Cognito JWT verification: https://docs.aws.amazon.com/cognito/latest/developerguide/amazon-cognito-user-pools-using-tokens-verifying-a-jwt.html
- Stripe Connect evaluation: https://docs.stripe.com/connect ; webhook signatures:
  https://docs.stripe.com/webhooks/signature ; sandbox: https://docs.stripe.com/connect/testing
- Texas TDLR: https://www.tdlr.texas.gov/tnc/operations.htm ;
  https://www.tdlr.texas.gov/tnc/ ; Houston airports:
  https://www.fly2houston.com/airport-business/resources/commercial-vehicle-permits/
  Confirm applicable requirements with qualified operator, regulator, airport and insurer before live use.
