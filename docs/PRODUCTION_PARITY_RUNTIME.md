# Production-parity runtime contract (#177)

**Status: development-only foundation.** The current Railway-compatible
`staging.py` remains a protected synthetic SQLite HTTP preview; it does not
read `RIDEGURU_MODE`. The new module is not an entrypoint, does not instantiate
providers or connections, does not expose an endpoint, and cannot authorize a
live launch. Do not set a Railway variable expecting it to change this release.
No Railway settings, charges, credentials or deployment have been changed.

## One product, separate data and integrations

The target is one production-grade domain/service layer, exercised with test
records in staging. Never ship alternative pricing, assignment, pickup PIN,
completion or ledger rules for test versus production. The standalone legacy
demo can continue on its own local fixtures while the common command path is
built; do not promote its SQLite or in-memory state to a live deployment.

| Dependency | DEMO (local) | STAGING (isolated test resources) | PRODUCTION (independently verified live resources) |
|---|---|---|---|
| Booking/finance authority | SQLite | PostgreSQL | PostgreSQL |
| Temporary proximity | Memory | Redis GEO | Redis GEO |
| Identity | Fixture identities | Verified identity adapter, isolated test realm | Verified identity adapter, live realm |
| Eligibility | Fixture eligibility | Verification provider sandbox/test realm | Verification provider, live realm |
| Payments | Simulated | Actual provider integration, sandbox | Actual provider integration, live |
| Location | Simulator | Simulator or authorized test device integration | Authorized device integration only |
| Routing | Catalog | Routing engine in isolated test environment | Routing engine on approved infrastructure |
| Notifications | Local | Test/sandbox provider | Live provider |

These are required *declarations for the target architecture*, not evidence
that the integrations currently exist. Staging uses the actual service code
and isolated test resources; simulations are confined to permitted boundary
inputs (e.g. GPS test events), never simulated successful payment or assignment
in the production-parity command path. The test device option is future work,
not approval to collect today's real location data. PostgreSQL/Redis staging
must use dedicated databases, schemas/namespaces, roles and service credentials;
Redis remains optional for an individual booking decision, never authoritative
for fare, eligibility, consent, assignment or payment. Missing cache readiness
at boot of the proposed parity runtime is a configuration/readiness error;
a post-start Redis outage must degrade proximity safely, without corrupting
bookings or silently switching to an unapproved store. The degraded runtime
policy and readiness checks require separate integration tests.

## Executable contract

`backend/runtime_mode.py` provides:

- `load_mode(server_environment)`: exact `RIDEGURU_MODE` values `DEMO`,
  `STAGING`, `PRODUCTION`, no default. The future trusted composition root
  must pass the process environment, not request JSON, headers or query data.
- `AdapterDeclaration`: immutable typed component, adapter kind and resource
  realm. There must be exactly one compatible declaration per required
  component. Reject duplicate, missing, mistyped and wrong-realm declarations
  before clients are constructed. Staging and live realms cannot be mixed;
  a demo fixture payment or SQLite even labeled as live still fails.
- `validate_declarations`: a side-effect-free policy check, including hypothetical
  live declarations for offline tests. A passing declaration is NOT evidence
  of a genuine provider implementation, credential isolation or readiness.
- `prepare_runtime`: creates only an immutable **non-live declaration plan**;
  no request override or env fallback. Production remains hard-disabled even
  when every hypothetical live declaration matches, and has no enable flag.
  Errors have bounded codes and component labels, not credential values.

No secret content, clients or DSNs are accepted by this module. `Realm.TEST`
versus `Realm.LIVE` checks adapter factory declarations, not the secret itself.
A wrongly labeled DSN/provider could defeat declaration-only checks in a
future runtime; actual isolation needs service-side least privilege, separate
deployments/accounts, credential and namespace validation without logging
secrets, and independently tested readiness. Do not treat the policy or an
environment variable as proof of those conditions. In-process tests of an
immutable plan or rejection of a request-mode argument are not HTTP attack
or release certification. The future HTTP boundary must not pass any
client-supplied environment or capability declarations to the composition root.

## Integration order and evidence gates

1. #131 / #172: complete durable PostgreSQL assignment and arrival, then
   verified pickup PIN/payment authorization/start, completion, cancellation,
   reassign, fare and ledger/receipt, audit and outbox. Use the same command
   handlers for staging and the future live composition. Replace test-state
   contracts deliberately; don't rename `*_TEST` or remove test namespaces
   as a shortcut. Test concurrency, idempotency, negative resource/role checks,
   crash/restart and transaction invariants on a real isolated PostgreSQL.
2. #167 / #174: connect authorized presence and GEO to the real driver
   availability path with authoritative PostgreSQL rechecking, consent, leases,
   revocation and TTL. Never use an availability hint as assignment authority.
   On ride start stop discovery/embedded route refresh, retain minimum necessary
   ride safety telemetry and user-initiated navigation (#176). Real-device inputs
   must pass consent, identity and freshness validation; don't trust the source
   label alone. Actual Redis server, loss/recovery, concurrent races and request
   counts in integration tests. Separate test and live namespaces/credentials.
3. #132: production-capable HTTP composition with startup checks, PostgreSQL
   pool, real Redis service, bounded workers, health/readiness, rate limiting,
   separate credentials and resource isolation. Run the same end-to-end service
   contract against staging and a non-live production-code test composition;
   multiple workers, failure injection, load and restore tests. Keep the existing
   protected preview while integration is incomplete.
4. Real identity/driver eligibility, payment provider sandbox and signed
   webhook reconciliation, validated routing/notifications and actual device
   tests; no provider credentials, charges or real personal data in CI.
   Independent specialist security, operational authority and release approval
   are still required before changing the production startup prohibition in a
   separate reviewed change. Nothing here authorizes live service.

## Tests and rollback

    python -m unittest discover -s tests -p test_runtime_mode.py -v

The unit suite uses only typed declarations and fictional strings; covers strict
mode selection and immutability, all eight components, every cross-realm
pair, missing/duplicate/wrong kinds, blocked fixture fallbacks, blocked
hypothetical production startup and no request-mode override in the API. It
makes no connections and does not establish actual PostgreSQL, Redis, payment,
identity or provider behavior. Existing entrypoints and tests are unchanged.
See PR evidence for regression/CI outcomes and explicit skips.

Rollback: revert the three additive files; no migrations, data conversion,
secret/config changes, runtime wiring or deployment to roll back. Coordinate
subsequent shared paths/approved scopes with #54 before integration.
