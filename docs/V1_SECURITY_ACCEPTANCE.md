# RideGuru V1 security acceptance and evidence register (#223)

**Not a certification or release authorization.** Protected V1 means a local,
isolated synthetic PostgreSQL/Redis application. This register distinguishes
evidence on the integrated `main` baseline from unmerged candidates and gates
that have not been met. The #177 production hard stop remains in force.
No real passenger, GPS, payment, document, live provider or credential is
authorized by these results.

## Evidence snapshot — 2026-12-25

| Ref / scope | Verified evidence | Boundary |
|---|---|---|
| M — actual main `7bce09984d4e0aee9d69e7fa725ec3febdc53ac8` | [Development checks 51737216858](https://github.com/kumarvvin/RideGuru/actions/runs/51737216858): 111 PostgreSQL/contract, 14 Redis, 39 combined tests, all required passed; general and optimization jobs passed. | Separate browser-ux job skipped on push by design; no claim of mandatory real-service browser acceptance on main. |
| B — passenger/business PR [#227](https://github.com/kumarvvin/RideGuru/pull/227), exact `0f15026f6e26cd76f6aed39bfe6014f7697e140c` | [PR development checks 51737627550](https://github.com/kumarvvin/RideGuru/actions/runs/51737627550) passed; Claude recorded advisory review with no blocking defects. | Not on main at snapshot; advisory review is not a qualified approval or merge. |
| P — approved parity [#229](https://github.com/kumarvvin/RideGuru/issues/229), validation-only `7d42bf9ed58f520c53ec263e882c940bdfbc3cc7` | [Combined run 51744109065](https://github.com/kumarvvin/RideGuru/actions/runs/51744109065): 116 PostgreSQL/contract +14 Redis +44 combined, all required passed; passenger desktop/390px browser selector and five existing driver browser tests passed. | Isolated integration candidate only; does not prove the new driver parity UI, mandatory browser workflow on main, real navigation/contact or live rides. |
| A — agent gateway draft [#231](https://github.com/kumarvvin/RideGuru/pull/231), exact `48bc38812e513aa1aefc5461baec685912608398` | In Codex Cloud, the gateway selector passed 13 tests on disposable PostgreSQL 16.16 with zero skips, including `test_real_scoped_reads_and_rotation_no_mutation`. See the [exact-head test record](https://github.com/kumarvvin/RideGuru/pull/231#issuecomment-8065311284). | Internal default-off gateway. [PR CI 51747592169](https://github.com/kumarvvin/RideGuru/actions/runs/51747592169) passed the existing checks. The real gateway case ran separately in Cloud and remains outside the mandatory CI selectors. Qualified independent review is pending. |
| S — [#228](https://github.com/kumarvvin/RideGuru/issues/228) | Approved staff read-console scope; M contains canonical staff, support and finance repository tests. | Protected staff authentication, capability-scoped HTTP, admin UI and browser parity not implemented in M. |

Re-fetch actual merge/head SHAs, CI jobs/logs and review status before a release
decision; mutable branch names, old green checks, model reviews and this
snapshot are not release authority. Distinguish canonical repository,
contract-only, real HTTP/browser integration and operational evidence.
A skipped test is **not** a pass. A candidate's result is not main's result.

## Threat model and acceptance inventory

Status: **M-tested** means relevant tests passed on M's synthetic suite,
**candidate-tested** means only an unmerged candidate, **partial** means a
control exists but its required deployment/negative coverage is incomplete,
and **open** means no evidence sufficient to accept that control.

| ID / threat | Existing control and check (implementation; actual test or evidence) | Status and acceptance gate |
|---|---|---|
| ID-01 Session theft, rotation, replay and disabled account | `backend/postgres_pilot_accounts.py` locks and rechecks identity/session; canonical digest, expiration, re-login/logout/disable. M `test_postgres_reservations.test_login_rotation_expiry_logout_disable_and_replay`. | M-tested for synthetic session; real OIDC issuer/audience/signature/revocation, MFA for staff, recovery, brute force and session theft response open. |
| AZ-01 Cross-account/role, forged caller actor | `backend/postgres_protected_preview.py` exact field catalog, static method map; scoped canonical commands. M `test_authenticated_lifecycle_and_cross_account`, `test_driver_current_rides_bounded_and_actor_from_session_only`, `test_actual_protected_http_journey_with_two_cookie_sessions`. | M-tested for protected passenger/driver; B business candidate and P parity must land and rerun; admin transport remains #228. |
| AZ-02 Staff insider, expired grant, separation of duties | `backend/postgres_staff_access.py`, `backend/postgres_console_reads.py`, `backend/postgres_support_compliance.py`, `backend/postgres_finance_reconcile.py`. M `test_session_capabilities_match_137`, `test_expired_grant_has_no_capabilities`, `test_access_follows_staff_roles`, `test_admin_capabilities_are_enforced`. | M-tested at repository level; **open** HTTP staff identity, current grant/capability snapshot, deny all nonstaff, scoped browser read and staff-write increment. No implicit trust in a client cap list. |
| WEB-01 Cross-origin request, cookie replay, invalid Host/content/body | `staging.py` bounded protected transport; `serve_preview_request` and current profile, exact action fields, CSRF marker, session cookie, no-store, security headers. M real protected two-cookie-session HTTP test and profile rejection tests; P real browser selector. | M-tested for exercised protected local cases only; mandatory integrated main browser steps (#215/#220), external HTTPS/proxy config and CSRF/CORS/Host/credential audit gates open. Secure cookies/TLS required for any external exposure. |
| WEB-02 Injection/unsafe output and local data access | No caller SQL in protected command catalog, parameterized canonical queries, bounded filter and cursor contracts, no dynamic action dispatch. M `test_only_exact_actions_and_fields`, `test_refs_cursors_filters_and_capabilities`, profile/scope rejection. B independent advisory DOM/storage review. | Partial; actual static/dynamic injection and output-encoding tests across completed app, admin pagination and CSP audit, file traversal, unsupported content types, query/body limits on exact release. |
| AB-01 Login abuse, request floods, excessive reads/concurrent work | `staging.py` bounded per-process queue/semaphore, API and login budgets and socket timeout; repository statement/lock limits. M real HTTP integration; A bounded gateway negative tests. | Partial; no multi-worker/distributed admission, per-account abuse metrics, service-level load/cancellation or adversarial stress result recorded. Set and measure limits before remote operation. |
| PR-01 PII/GPS leakage, retention, account deletion/export | Protected test profile restricts synthetic data; normalized durable state; Redis GEO authoritative only as hints with bounded expiry. M `test_real_expiry_and_bounded_watermark`, `test_context_roles_and_geo_provenance`; P fixture-only coarse destination/readiness, no real contact. | Partial; production purpose/consent, location minimization, retention/deletion/export with legal-hold exception, authentication and redaction tests, no identity/document collection until authorized. |
| AI-01 Prompt injection, tool/role/SQL/URL misuse, data exfiltration | A `backend/agent_tool_gateway.py` defaults OFF. Pure tests exercise its fixed catalog, input validation and output projection. PostgreSQL tests verify passenger ownership, driver role, unchanged persisted state and zero Redis access. | Candidate-tested against the canonical read paths. Qualified independent review and future model-adapter evaluation remain open. |
| AI-02 Stale/revoked result, model coercion, timeout/loop | A uses expiring ride handles, fresh canonical reads and bounds for attempts, lifetime, waiting, output and concurrency. Pure tests reject forged, expired and cross-turn handles and late results. Actual PostgreSQL verifies rejection after logout or session expiry. | Candidate-tested. The timeout bounds caller waiting. Database cancellation and service load testing remain open. Any future write tool requires fresh human consent bound to actor, action, resource, version and idempotency key. |
| TX-01 Double booking, replay, cancellation/start races | Normalized PostgreSQL constraints, transaction locks, command receipts and audit/outbox; M `test_request_idempotency_and_scope`, `test_authenticated_two_workers_reserve_race`, `test_assignment_release_race_and_reoffer`, `test_start_cancel_race_and_rollback`, `test_rollback_event_and_command_receipt`. | M-tested synthetic; exact final combined race/restart/migration evidence before test release; process crash/outbox recovery and capacity workload before production. |
| SA-01 Unauthorized dispatch/vehicle/eligibility, GPS spoofing or stale lease | PostgreSQL authoritative eligibility and assignment; Redis short-lived consent/lease, canonical hold/compliance recheck. M `test_invitation_expiry_and_vehicle_capacity_rechecked`, `test_hold_wins_against_a_concurrent_assignment`, `test_revocation_before_offer_and_hold`, `test_revoke_between_redis_and_database`, `test_full_trip_and_capture_without_cache_after_hold`. | M-tested synthetic. P decline/online/reassignment readiness not yet merged. Real driver/vehicle checks, verified pickup and incident/SOS operating coverage, no real GPS or live allocation before launch gate. |
| FI-01 Double/forged capture, unauthorized financial views | Canonical payment evidence/ledger/test capture and balanced transaction checks, no provider evidence from client, scoped reconciliation reads. M `test_completion_capture_rollback_and_concurrent_commands`, `test_start_rechecks_payment_expiry`, `test_full_journey_retry_and_balanced_synthetic_journal`, `test_reports_are_read_only_one_snapshot_and_refuse_partial_sources`. | M-tested simulated gross only. Real provider sandbox signed webhooks, reconciliation, fare/tax/cost recovery/refund/dispute/payout and financial control approval open; no payouts or real charge. |
| AU-01 Tampered audit and sensitive logging | Canonical append-only staff/business/case/finance records and transaction audit; M `test_roster_audit_and_immutability`, rollback/receipt tests. `staging.py` suppresses request headers/body/URL, returns bounded errors. | Partial; structured redacted and access-controlled logs, alert routes, retention, correlation and independent audit sampling before remote launch. No raw contact, PIN, GPS, account credential, payment reference or prompt in logs/metrics. |
| IS-01 Environment mixup / excessive DB/cache authority | `PreviewSettings`, migrations and schema/namespace isolation, disposable fixture identity, rejects wrong profiles; M `test_reject_mode_credentials_and_scope_conflicts`, `test_real_startup_restart_and_isolated_fixtures`. | Partial; provision separate service identities with demonstrated minimal grants, no exposed DB/cache or shared test/prod keys; secrets manager, rotation, encryption in transit/rest and network egress/ingress policy open. |
| SC-01 Vulnerable dependencies, image, license or secret exposure | Development workflow uses read-only contents permission and `persist-credentials: false`; no new deps in A. M static workflow review (see below); existing service tests and template lint are not vulnerability scans. | Open dedicated dependency, secret, SAST, container and license scan evidence; pin verified scanner versions/digests, review findings privately and independently; no workflow permission/config changes in this docs scope. |
| GOV-01 Untrusted contribution, coerced AI approval, workflow substitution | Proposal-scope and governance advisory workflow check base SHA/code and read-only PR token; governance requires qualified independent approvals. Existing policy is not proven protected ruleset enforcement. | Partial; enforce branch protection/rulesets, trusted workflow provenance and merge-time recheck of exact proposal revision, approvals, roster, CI head and sensitive path changes. AI never approves/merges/releases. |
| DR-01 Database loss, accidental deletion, corrupt journal | Local migrations and rollback/connection cleanup tested. M `test_success_and_rollback_close_real_connections`, `test_assignment_rollback_and_expiry`, `test_rollback_event_and_command_receipt`. | Open encrypted backup/point-in-time restore on disposable copy; compare counts, ledger balances and invariants; record recovery time/data-loss/restore drill and owner. |
| OP-01 Incident, secret compromise, outage or unsafe service | `SECURITY.md`, `docs/PRODUCTION_ENGINEERING_PLAN.md`, #177 hard stop; no public or live app authorization. | Open staffed response/runbook, private disclosure and incident exercises, monitored failure alerts, rollback and independent security/operational sign-off. No operational readiness or penetration testing claim. |

## CI trust-boundary review (snapshot M)

Reviewed the actual main workflow sources, not the validation branch:
- `.github/workflows/ci.yml`: development jobs use `permissions: contents: read`;
  checkout credential persistence disabled; normal push/pull_request triggers.
  Fixture database credentials are disposable CI-only, not a production secret.
  Existing PostgreSQL/Redis selectors are mandatory, but the new agent file
  requires explicit execution with disposable PG DSN; general discovery with
  service skips is not that evidence. Required driver/passenger real-service
  browser workflow remains pending integration under #215.
- `proposal-intake.yml` has `contents: read` and `issues: write` to update issue
  advisory from trusted default-branch code (feature issues, not PR code).
  `proposal-link.yml` (contents/issues/pull-requests read) and
  `governance-advisory.yml` (contents read) select the actual PR base SHA,
  disable checkout credential persistence and do not grant review/release
  permission. The scoped workflow token is not a production credential.
- These source checks are not proof repository protection, workflow provenance,
  pinning by immutable hash, Actions settings or access controls have been
  enforced. Existing action major-version and container tags must undergo
  separately reviewed pinning/updates; do not claim a verified software bill
  of materials, scanner pass or untrusted-PR secret policy until inspected
  and tested by authorized maintainer. Do not give untrusted PR execution
  access to credential/production resources.

## Security scan work package (not yet executed)

A separately reviewed CI proposal after mandatory browser integration must
identify exact versions or immutable digests, database/lockfiles/image/commit,
read-only permissions, no deployment access, resource/time bounds, output
redaction and artifact retention. No scanner installation, CI edit or
secret provisioning occurs here. Suggested evidence categories (tool choice
and version to be independently approved):

| Check | Gate evidence |
|---|---|
| Python/dependency and application frontend dependency vulnerability & license audit | exact dependency lock/inventory and SBOM, database version/date, identified risks and open remediation; applicable license review (including AGPL obligations) |
| Secret scanning (tree and appropriate history), static analysis / unsafe patterns, configuration analysis | exact commit and tool version; private finding handling, false positive review, no raw secrets/vulnerability repro in public issue |
| Container and operating-system package scans | immutable build/image digest, base image and dependency provenance, findings, fixes and rerun |
| Independent dynamic application and penetration tests | completed integrated auth, object/capability separation, admin and agent misuse, privacy, abuse/availability, configuration and transport in approved isolated environment; independent signed finding dispositions |

Reject/stop release on unresolved critical security, safety, payment,
privacy or integrity defect; high findings require explicit qualified review
and documented disposition, not automatic suppression. Confirm actual scan
exit status, coverage, artifact integrity and no unexpectedly skipped stages.
Open risks remain visible. Report vulnerabilities through private
`SECURITY.md` mechanism, never public logs/issues.

## V1 acceptance checklist and hard stops

### Protected functionality/test release (#210, Phase 1–2)

- [ ] Exact main contains independently reviewed #227, #230, #229 and #228
      parity work; remaining V1 feature scope verified against the checklist.
- [x] Actual isolated PostgreSQL gateway test executed and reported on the
      exact #231 candidate (A above).
- [ ] Required service job includes passenger, driver and (when implemented)
      admin browser acceptance on the exact integrated commit with zero skips.
      Repeat the real gateway check on the integrated acceptance commit.
- [ ] Session/roles/ownership, tampering, stale versions, input bounds, CSRF,
      data isolation, redaction, privacy, no secret exposure, race/idempotency,
      assignment/payment invariants and regression evidence assessed by
      qualified independent reviewers; no critical blocker.
- [ ] Agent gateway remains off/no provider; canonical manual app works;
      no unsupported admin tools or writes.
- [ ] Security evidence refreshed against exact final artifact; threat
      model findings and scan scope/results recorded, test data only,
      startup/restart and protected fail-closed profile verified.
- [ ] Owner separately authorizes explicit Railway test environment
      deployment of immutable artifact; verify isolation, rollback and
      no public access or live financial/identity/device location handling.

### Production engineering and public/live service (Phases 3–4; #177)

- [ ] Real OIDC/session/MFA and recovery, role/resource/consent controls,
      verified driver/vehicle/insurance/operator/safety approval; payment
      provider sandbox, funds/reconciliation/payout controls, incident duty
      coverage and applicable legal/operating sign-off.
- [ ] Segregated secrets/least-privilege service accounts, TLS, encryption,
      private network, key rotation, retention, monitoring/alerting; no
      raw PII/financial/GPS data in telemetry/model or CI.
- [ ] Verified dependency/static/container/secret/license scans, independent
      security testing and threat review, protected workflow/review rules,
      no unresolved blocking findings.
- [ ] Encrypted backup restore/recovery/rollback exercises and measured load
      acceptance. Use the proposed production plan RPO/RTO targets as targets,
      not observed guarantees. Validate restored booking and ledger integrity.
- [ ] Escalation, incident response and stop operation rehearsed: stop new
      work on suspected security/safety/financial integrity compromise,
      preserve redacted evidence privately, revoke affected identities/keys,
      verify state and recovery, independently authorize restart.
- [ ] Independent qualified release sign-off and explicit owner production
      authorization with #177 gate satisfied. No model has authority to
      clear any of these checks.

Rollback for this document: no data, schema, runtime, permissions or deployment
change; leave the documentation PR unmerged or revert it by normal review.
Update this register with new exact SHA, job link, distinct pass/fail/skip
counts, controlled evidence, remaining risk and accountable review at each
acceptance gate. A change to the register is not a change to the gates.
