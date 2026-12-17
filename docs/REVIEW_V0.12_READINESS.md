# RideGuru / AeroRide — v0.12 technical, functional, performance and UX audit

**2026-12-17 | Baseline: v0.12, commit b80d068951eced1d290aef59c4c1c0286fea142d (PR #17).**
Hardening proposal #19 (v0.12.1 draft). No production authorization, paid provider calls,
real identities, customer transport or cloud deployment. Review is by the development
assistant, NOT independent specialist approval. Prior v0.12 development CI completed
successfully; its independent proposal-scope verification remained blocked.

## 1. Executive decision and product boundary

**NO-GO for live use. GO for local synthetic development.** The verified workflow is a
materially useful prototype, not Uber/Namma Yatri production parity. Do not declare that
all features are complete or that reliability, driver certification, financial or
commercial readiness are proven.

The current Master Requirements v5.0 (sections 1–4 and controlling sections 61–63)
explicitly restricts launch to airport transport (OE-02). RideGuru is the broader open
community platform; AeroRide remains its airport-transfer product, AeroLoop the return
optimizer. Make identity, ride lifecycle, eligibility, assignment, ledger, support,
events and governance reusable. General local/intercity rides, immediate dispatch and
sharing require separate service availability, route and fare policy, risk review and
operating approvals. No non-airport API or product is enabled by this review.

Baseline examined: current community/pilot code, tests, requirements sections above,
[FULL functional register](FUNCTIONAL_COMPLETENESS.md), and pinned
[Namma Yatri ride lifecycle](https://github.com/nammayatri/nammayatri/blob/37680c20dc90fdb775c93dfea6fa1d3df87b2433/docs/backend/06-ride-flow.md).
This is a focused risk/critical-workflow assessment, not a signed verification of
every one of the 76 pages of the master requirements.

## 2. Verified functional scope and remaining launch gaps

| Requirement family | v0.12 verified synthetic functionality | Missing / acceptance for actual use |
|---|---|---|
| PAX-01–03 accounts, search, quotes | password-based synthetic roles, scoped offers, class/capacity and stops, atomic simulated checkout | production auth/MFA/recovery, guest/link, addresses/geocoding, flight date/number, actual time/fees, complete fare disclosures |
| PAX-04, DRV-02–03 scheduling | advanced airport request, preferred-first/only consent, retry, repeat, driver availability, independent bidding, route feasibility | true round trip with separate commitments, consented preferred backup, fairness metrics, shift/break and expiry renewals, accurate routes |
| PAX-05, DRV-04, SYNC-01–03 journey | coarse readiness and stale states, consented transient location, PIN, stage state machine, mock delay | actual flight/terminal, staging, map/navigation, masked communication, live ETA, family sharing, auto-notifications and offline recovery |
| PAX-06, OPS-01 recovery | passenger cancel, driver release, retained agreed fare and eligible replacement, late-cancel review flag | staffed escalation, no-show adjudication, PIN recovery, payment/fee transparency, rebook fallback and incident review |
| DRV-01 eligibility | synthetic approved vehicle/documents, equipment and cleanliness checks, expiry/safety-hold enforcement | real driver/background/vehicle and permit/coverage proof, recurring evidence and reviewer renewal, appropriately scoped safety hold |
| DRV-05, ECO-01–04 finance | integer-cent itemized zero-commission quote, simulated auth/void/capture/refund/payout, balanced ledger and receipt | approved cost policy, actual payments/webhooks/reconciliation, refund after payout, tax/tolls and legitimate compensation rules |
| PAX-07–10, DRV-06–08 convenience | route-aware scoped return advisory, modeled stops, vehicle/access requirements, favorites and repeat | shared/paired offers and discounts, concierge/merchant/rental, guest/group, business/rewards, actual accessibility, ratings/lost items/support |
| OPS-02, GOV/OE | audit/outbox, local reviewer desk; repo proposal intake and test CI | segregated duties, mandate and membership, incident coverage, independent review, live operator permissions and approved policies |
| Quality/availability | unit/HTTP smoke, transactional restart, optional mocked routing | real-world device, security, disruption, load and failover tests; service-level metrics and actual operator readiness |

## 3. Reproduced defects and action register

Priority P0 = blocks real passenger service; P1 = major controlled-pilot UX/quality,
P2 = improvement. Fixed below means code+local regression evidence in draft only.

| ID / severity | Observation, evidence | Action / status |
|---|---|---|
| Q01 P0 Safety reviewer UI | authenticated IDs are reviewer UUIDs, but showCases compared ID to literal reviewer; reproduced by executing frontend JS with reviewer role. Report shown but no acknowledge/resolve. | **Patched:** use actual authenticated role; preserve API authorization. DOM-logic regression passed; rendered browser pending. |
| Q02 P0 Driver renewal | approved day-2 booking; after 25 hours eligibility status becomes ELIGIBILITY_REVIEW yet availability effective=true. No reviewed cleanliness renewal. | **Open:** verified fresh attestations, expiry reminders, readiness expiry, support/reassignment when not renewed. Never let self-claims bypass inspection. |
| Q03 P0 No-show/PIN continuity | legitimate driver arrival plus 16 min, no-show recorded; passenger reissue PIN 409, reviewer retry 409 and ride remains ASSIGNED. Failed PIN reissue limits likewise require support. | **Open:** a scoped reviewer adjudication and documented mistaken-no-show recovery, valid refreshed identity/PIN; preserve fare and dispute audit. No unsafe bypass. |
| Q04 P1 Default pickup mismatch | UI chose 24 hours ahead, driver default availability 24 hours, request duration exceeds availability: no eligible invitation in probe. | **Patched:** editable sample time 2 hours ahead; Houston time displayed alongside device input. No flight-cutoff recommendation claimed. |
| Q05 P1 Capacity/UI | 4-seat sedan input allowed 4 bags; backend allows 2. Wheelchair/child-seat constraints not shown until rejected. | **Patched:** occupied-seat/cargo bounds, equipment constraint, visible explanation; backend remains authoritative; parity tests. |
| Q06 P1 Booking retries | two same-detail submissions with fresh request IDs create two records. Existing backend dedupes same key; UI minted new key each click including ambiguous response. | **Patched:** reuse same in-memory request ID on same-detail uncertain retry, scoped to actor. Explicitly warn when changing details; after confirmed success, intentional new requests allowed. Persist/query outcome across reboot in future. |
| Q07 P1 Dispatch access/fairness | 12 eligible synthetic profiles; first 8 identical in all 3 retry rounds, only 8 ever contacted. | **Patched:** prefer uninvited eligible candidates, stable per-ride hash tie-break. Existing preference and eligibility checks retained. 8 per round, max 3, no universal fairness guarantee at higher supply. |
| Q08 P0 Safety escalation | a pre-start identity report blocks that ride, but another future trip can still invite the same driver; no scoped cross-trip triage policy. | **Open:** fast independently reviewed risk triage, temporary scoped precautions where justified, support/appeal, evidence and continuity. No automatic guilt or punitive rating logic. |
| Q09 P0 Scale/capacity | tested 101st booking returns 409. All requests re-read/serialize state and audit; concurrent reads severely queue. | **Open:** replace full-state storage and writer-lock reads, indexed range/owner queries, pagination, segregated telemetry; preserve transactional assignment and ledger. |
| Q10 P0 Financial edge cases | refund simulator only before payout and late cancel is review flag; no real compensating settlement, provider reconciliation or fee preview. | **Open:** external test environment, partial refunds and after-payout reconciliation, cancellation consent and independent financial authority before live use. |
| Q11 P1 UX navigation | all 15 form inputs, mixed active/history and long cards, raw IDs/status codes, manual refresh, sequential per-ride offers calls, no ordinary support flow. | **Partly patched:** optional preferences/stops collapsed, readable airport names, time and validation hints, responsive wrapping and destructive-cancel confirmation. Full task-based UX redesign and usability proof open. |
| Q12 P0 Security/operations | local-only identity, single reviewer role, no production secrets, deployment auth/rate limits or staffed incidents; ephemeral GPS tied to one server. | **Open:** role-scoped least privilege, independent duty/approval, production MFA/session lifecycle, TLS/secrets and threat model, event/audit safeguards, privacy retention, monitoring and tested recovery. |

No findings imply actual crime or driver wrongdoing. Prices are illustrative; anomaly
review is not a claim that price predicts crime. Any real approval, legal/insurance
classification, incident procedure, accessibility and airport authority remain external gates.

## 4. Measured performance

Actual loopback authenticated HTTP, SQLite in fresh temporary directory, Python
3.12.16, Linux, 9 reported logical CPUs. Eight approved, available synthetic drivers;
10/50/100 *open* scheduled requests (80/400/800 invitations). Each stage adds
requests sequentially; 40 read calls (alternating owner requests and driver
invitations) at 1 and 8 worker threads. Times include HTTP, JSON and server work,
not external networks, map providers, device render, concurrent writes, multi-process
or prolonged steady state. No errors in measured sets. Test script
`python scripts/review_load_benchmark.py`; fixed-cap rejection verified.
Latency ms, p95 nearest-rank, one run at each stage (variation expected).

| Active requests | Baseline create p95 | Baseline read p95, 1 worker | Baseline read p95, 8 workers | Baseline throughput, 8 workers | Patched read p95, 8 workers | Patched throughput |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 34.5 | 16.0 | 341.2 | 87.8/s | 247.7 | 88.1/s |
| 50 | 29.1 | 50.4 | 1578.8 | 22.1/s | 1457.4 | 21.9/s |
| 100 | 71.3 | 83.2 | 2507.3 | 14.8/s | 2511.3 | 14.8/s |

At 100 requests database ~811KB before patch, 1,268 entity rows. This is an
open-bookings fixture, not an estimate of a million completed ride storage.
Hardening is not a throughput upgrade. SQLiteMarket.transaction uses BEGIN
IMMEDIATE even for reads, load includes entire entity and audit history, save
walks all maps and _refresh checks all invitations. Driver eligibility and
itinerary scans repeat. Passenger page requests offers separately per open
record; driver/reviewer panels use multiple sequential APIs. GPS buffering is
ephemeral but every location operation uses the same SQLite transaction.

**Architecture remediation, after immediate safety/functional fixes:**
- Keep pure policy domain functions. Separate read-model access from mutations,
  index current assignments by driver/pickup, invite/query by participant/expiry;
  paginate history, avoid loading audit inside each transaction. Batch scoped
  dashboard data, not broad public inventory. Preserve unique constraints,
  optimistic versioning, atomic booking/ledger and durable transactional outbox.
- Benchmark portable PostgreSQL/PostGIS locally next; keep SQLite demo mode.
  Separate consented short-TTL location hot path (e.g. Valkey/Redis), geospatial
  indexing and bounded event workers. Do not cache away authorization checks;
  revoke GPS and user access on reassignment and completion.
- Plan meaningful test data at 10K/100K/1M historical trips separately from
  concurrent active requests; stress create/checkout race, GPS writes, webhook
  duplicates, burst cancellation and loss/recovery. Profile and measure actual
  CPU, storage/IO, p50/p95/p99, throughput, error rates, resource cost, retries
  and recovery. Do not remove synthetic caps to simulate production readiness.
- Proposed acceptance goals (not observed guarantees): at an agreed pilot load,
  p95 read <300 ms, write <500 ms, no duplicate confirmation/ledger, no unauthorized
  response, validated outage recovery; confirm actual service budget before scaling.
  Compare self-host and managed infrastructure only after workload evidence.

## 5. Usability and accessibility review

Current frontend is one HTML page. Positive: simple form with explicit labels,
clear sandbox notice, independent driver quote breakdown, distinct passenger,
driver and reviewer panels, visible task statuses and failure messages. Gaps:
configuration-like controls and status codes, no progress timeline or navigation,
manual refresh, repeated cards, long identifiers, no task priorities, no proactive
notifications, unsafe-to-assume ease of use without mobile and human testing.

Immediate bounded patch (Q01/Q04–07/Q11) includes semantic labels, accessible status
region near booking, native form validation and equipment bounds, optional details,
destructive cancellation confirmation, focus on errors, mobile CSS for long IDs
and 44px action targets. No actual screen-reader or rendering assertion from a
DOM stub. A browser smoke was attempted locally: Playwright present, Chromium
wrapper present, underlying binary missing. **Visual and interaction testing on
real browser/device remains incomplete locally.** Added PR-only Chromium CI
smoke, with mobile viewport overflow checks, onboarding/booking/offer/checkout
and safety acknowledgment/resolution. Its CI result must be checked separately.

Target product UI (next):
1. Rider: simple airport or home transfer selection, flight/date or pickup,
   party/bags, compatible class; advanced stops/access options only as needed,
   quote comparison (total and exact status), explicit confirmation. Trips tab
   with next pickup, current driver and flight/readiness timeline, change/cancel
   fee preview, backup status, receipt and Help. Flight and pickup timezone distinct.
2. Driver: next confirmed ride, safe en-route/arrival/start actions only when
   allowed; separate available rides, return pairing, schedule and earnings.
   Show route/drive/wait/deadhead and independent net calculator before commitment.
   No distracting interactive entry while driving. Alerts distinguish advisory,
   urgent schedule conflict, replacement and safety issues.
3. Reviewer/support: priority queue (safety, pickup at risk, no-show, renewal,
   payment, lost items), role-scoped actions, timestamps, reason, ownership and
   tracked handoff. No disclosure of raw PII or automated adverse decisions.
4. Test on iOS/Android and desktop at 320–1440 CSS px, zoom 200%, keyboard and
   screen reader, readable contrast, clear focus, touch controls, poor/no network,
   stale data and lapsed session. Real usability sessions with airport travelers
   (including accessibility needs), drivers and support. Proposed task goals:
   first basic booking <60s excluding sign-in/provider wait; no horizontal scroll,
   clear confirmation and recovery; measure completion rate and failures rather
   than claim usability from static CSS. Target accessible WCAG 2.2 AA design;
   independent accessibility assessment remains required.

## 6. Evidence and next increments

- Baseline 102 community tests, four live loopback HTTP smoke scripts, prior full
  GitHub development CI success. v0.12.1: 103 community tests, same four HTTP
  scripts, JS syntax and actual frontend function DOM-stub regression.
- Run `python scripts/review_edge_probes.py` for synthetic observations (not
  acceptance). Run `node scripts/review_ui_logic.cjs` for UI function regression.
  Optional `python scripts/review_browser_smoke.py` after installing Playwright
  and Chromium in a development environment; CI installs test-only dependencies.
  Full production/security/visual/scale verification is not claimed.
- Next prioritized work: (1) Q02/Q03/Q08 safe renewal, no-show/PIN continuity and
  safety escalation; (2) support/rating/lost-property proposal #18, incident and
  finance disputes; (3) airport data and notifications, address/vehicle experience;
  (4) scalable storage/dispatch and UX usability iteration with acceptance targets;
  (5) real provider sandbox/security/operating gates. General service expansion
  later. Proposal links are drafts, not merge or deploy authorization.
