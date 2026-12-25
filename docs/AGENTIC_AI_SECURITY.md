# RideGuru agent-ready architecture — protected V1, #223

Status: internal, default OFF, synthetic-only tool boundary. This is not a
model, HTTP API, production feature, security certification or launch decision.
The app continues to use its existing passenger and driver controls unchanged.
No agent is required to sign in, book, assign, cancel, navigate, pay or obtain help.

## Architecture and trust boundaries

```mermaid
flowchart TD
  UI[Passenger or driver app] --> Auth[Existing protected transport and server session]
  Auth --> Manual[Ordinary app controls]
  Manual --> Canonical[Canonical PostgreSQL APIs]
  Auth --> Turn[Optional trusted agent turn — OFF by default]
  Turn --> Gateway[Static typed read-only gateway]
  Gateway --> Canonical
  Canonical --> PG[(PostgreSQL system of record)]
  Gateway --> Project[Strict projection — short-lived advisory result]
  Project --> Model[Future local or approved model adapter — not wired]
  Model -. untrusted tool name and exact arguments only .-> Gateway
  Canonical -. existing dispatch only, never agent tools .-> Redis[(Ephemeral Redis)]
```

- Existing protected transport must validate profile, HTTPS/local origin, HTTP
  input bounds, login/session and CSRF before **trusted server** code constructs
  a turn. It must never construct the session from model/client text, expose
  the token, or pass a model-supplied executor. This increment does not modify
  transport, start a listener, add a route, send data to a model, or wire a UI.
- `TrustedAgentSession(profile, role, token)` accepts only the existing
  `postgres-core-test` profile with passenger/driver roles. It is an internal
  application context, not a role grant. The existing
  `PostgresProtectedPreview.execute` and its session-scoped reads reauthenticate
  the token, canonical role and resource ownership on **each** read. An
  application context with a wrong/stale role cannot widen canonical access.
- The finite tool table accepts literal names and exact arguments; never use
  generic method dispatch, SQL, code, URLs, shell, filesystem, credentials,
  caller-supplied identity, payment proofs or arbitrary schema selection.
  No admin tool, role, support case, business roster, return optimizer tool,
  provider, external request or autonomous side effect is exposed. Business
  APIs and additional parity endpoints must land and be independently reviewed
  before separate scoped agent extensions. Emergency/SOS remains deterministic.
- Model text, tool arguments and data are untrusted. Output is constructed from
  recognized enums, bounded numbers, normalized UTC timestamps and booleans,
  not raw rows or free-text strings. Redaction is by explicit allowlist, not
  only key-name filtering. No account/driver/vehicle/offer/ride database IDs,
  addresses/catalog/pickup details, contact, GPS, provider/payment references,
  actual capture, PIN/credentials, notes or arbitrary source text are returned.
  Synthetic fare quotes are clearly quotes, never net earnings or payment.
- A service failure, revoked/expired session, unsupported profile, invalid
  arguments or result, or timeout fails closed. Only bounded, known error
  codes reach the caller; database details/arguments/credentials never become
  agent output. No cache fallback, retries, fabricated recommendations, or
  logging of sensitive context is added. Existing manual app has no dependency
  on this module.

## Initial tool catalog

This catalog is static information; returning it does not imply a currently
valid session or resource grant. Canonical authorization occurs per call.
The application must own a new short-lived gateway instance for each turn,
never share instances across users, and close it on app cancellation/signout
and when abandoning a result. It must use `model_view()` immediately before
rendering or future delivery. Never cache or reuse delivered model text as
authorization; close/expiry cannot retract text already delivered.

| Tool | Role | Exact arguments | Projected advisory result |
|---|---|---|---|
| `passenger_history` | passenger | `{"limit": 1..10}` (integer) | Own latest ride phases and versions, random turn-local ride handles, page limit and potentially-full flag; no IDs/timestamps of past rides |
| `passenger_ride` | passenger | `{"ride_handle": "<current 16-character opaque handle>"}` | Fresh current owned phase/version, scheduled window, seats, up to 10 actual synthetic USD fare quotes and expiries (no offer IDs); truncation indication |
| `driver_dashboard` | driver | `{}` | Existing eligibility display flag, bounded dashboard counts, closed reservation count, up to 10 own held schedule windows/phases/version/seats, as-of time and truncation indication; no payout, capture, identity or location |

An opaque handle is created only from the authenticated passenger history
and is usable only in that gateway until its history observation expires or is
replaced. A new read checks ownership and returns **current** status (including
canceled). It does not trust an old result or allow model-supplied raw IDs.
Result lifetime is five seconds maximum; turn lifetime 20 seconds; at most
four attempts (including malformed ones); one in-flight read per turn and a
process-wide cap of four outstanding canonical reads; no queue/retry.
A call waits up to seven seconds or the remaining turn budget and drops late
results. Response envelope is limited to 8 KiB. The wait timeout is **not**
PostgreSQL cancellation; an already-running read may finish under the existing
canonical connection/lock/statement deadlines, retaining its global slot until
it really finishes. No write capability exists, and a timed-out turn closes.
Before any public integration add service-wide/per-principal admission/rate
limits, actual end-to-end latency/connection budgets and cancellation tests.
The local adapter has no authorization side effect; receiving an observation
does not establish readiness, eligibility, assignment, booked price, payment
or permission to act.

## Future agent-enabled workflows (separately governed; no code here)

- Passenger: choose a destination and explain eligible current offers,
  clarify price/terms, prepare an explicitly confirmed canonical booking,
  change or cancel proposal. Address/map/provider integration requires privacy
  design and reviewed tools.
- Driver: summarize own schedule, present deterministic conflict/return-trip
  suggestions calculated through approved canonical optimization reads, and
  provide voluntary options that do not jeopardize confirmed pickups. Never
  select a driver or change a fare/ride on behalf of a model.
- Support/operations: scoped read and evidence-assisted human triage once
  protected staff sessions and capability-specific APIs are complete (#228);
  no raw case notes, staff privileges, admin agent or automated adjudication.
- Any future write tool requires a **separate approval**, exact typed proposed
  action, fresh human confirmation bound to actor/resource/version/action and
  a one-use idempotency key, canonical policy/role/ownership/eligibility/payment
  verification, audit and explicit outcome. Model output or an old observation
  is never a confirmation or evidence. No model in emergency handling.
- External/local model choice, provider privacy and licensing, budget, prompt
  injection testing, independent evaluations, redaction/audit, egress controls,
  observability, incident stop switches and model-off fallback remain gated.
  No model SDK, provider credential or model configuration is included.

## Threats, controls and evidence

Evidence refers to synthetic tests, not a production security assertion.

| Threat/control | This increment's proof/design | Unfinished gate |
|---|---|---|
| Model identity spoofing / unauthorized cross-role reads | Exact model arguments, restricted context and static catalog; canonical scope per read; pure negative tests, optional actual PG test | Run new gateway PG test mandatorily with real service; independent review |
| Role/handle replay, stale result or lost session | Turn-bound handles, fresh canonical reads, expiring observations, close/timeout; pure tests; canonical existing role/revocation test coverage | Mandatory new gateway integration and UI session-loss/abort tests before wiring |
| Prompt injection, arbitrary execution and sensitive data | No free text in projection, no arbitrary calls/IDs/URLs/SQL/writes, no provider, no raw errors; projection tests include hostile extra fields | Adversarial evaluation of actual future model/adapter; data-minimization/privacy review |
| Resource exhaustion | Fixed call/input/response/lifetime bounds, busy/timeout/close tests, global outstanding read cap | Cross-worker/admission throttles, measured load, query cancellation and provider timeouts |
| Financial/safety mutation | No mutation surface; canonical transactional flows unchanged; no contact relay or eligibility authority | Actual finance, duty separation, support/privacy, compliance and release review |
| Browser auth, CSRF/Host/Origin, no-store, session rotation | Unchanged protected transport; actual service/browser evidence in the existing #202/#215/#221 tests, not claimed by pure gateway tests | Integrated main/mandatory driver browser CI, staff parity, real identity/MFA, TLS and attack testing |
| Database/cache isolation and retention | Existing isolated PostgreSQL schema, no additional store or Redis call by read tools; no prompts or logs added | Production least privilege, short retention, key rotation, encrypted transport/backups, restore and incident drill |
| Supply chain and review | No dependencies, workflow permission or secret changes; existing CI remains read-only for development checks | Pinned scanners, dependency/license, secret/static/container scans; protect commit/merge checks and independent reviews |
| Public deployment | Retain #177 hard stop, #210 frozen scope and explicit release approval; no deployment | Actual production identity, backups/restore, independent pen test, provider contracts, on-call and all release controls |

## Acceptance and limitations

Run the new pure tests from the repository root:

    python -m unittest discover -s tests -p test_agent_tool_gateway.py -v

The optional actual PostgreSQL test uses a disposable local `rideguru_test`
database, isolated schema, real canonical session and ride reads, and a Redis
tripwire (these tools must never access Redis). To require its execution, set
`RIDEGURU_TEST_PG_DSN` to the existing disposable test configuration,
`RIDEGURU_REQUIRE_PG_TESTS=1`, and run the same command. Do not use live data or
print credentials. Test rotates/revokes/expires sessions, checks both riders'
ownership, incorrect role, driver dashboard, no new persistence and no Redis
writes/reads. Existing mandatory CI selectors are `test_postgres*.py` and
`test_pg_redis*.py`, so the new named test file is currently in the general
discovery suite; the real-service method is skipped without a PG DSN.
This first increment does not alter CI. A separate reviewed selector or
equivalent isolated real-service evidence is required before calling this
gateway service-integrated or merging it as accepted. Do not report the skip
as pass. The existing service suites still run unchanged.

The separate V1 security acceptance register under #223 and post-browser
integration scans must map actual checks to exact revisions and open gates.
No security certification, live AI enablement, general admin parity,
production operation, payment authority or release approval follows from this
design. Rollback: leave the new files unmerged or remove the unused module; no
schema, session, application or data migration is needed.
