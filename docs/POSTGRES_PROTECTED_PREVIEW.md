# Protected PostgreSQL + Redis core-test preview (#202)

This is a narrow **synthetic local core test**, not the production-parity
STAGING runtime defined by #177. It is not a Railway release or approval
to change existing services. The default SQLite preview is separate; no
fallback or dual writes. Two passengers and two drivers, no reviewer/admin.
Existing SQLite features are not automatically PostgreSQL parity.

## Startup contract

The owned open_preview_runtime(env) factory validates startup-only
configuration and returns a ready composition, with no listener. staging.py
selects this profile before opening any store or binding the HTTP listener;
SQLite remains the default and rejects mixed PostgreSQL settings. The owned
serve_preview_request(handler, runtime) adapter uses the existing staging
Handler's Host/Origin checks, budget,
cookie and CSRF marker, response headers and positive action/field allowlist.
It rejects HTTPS-proxy, unknown routes, query strings, oversized/duplicate-key
JSON, caller identity and payment evidence. No raw session token is returned.

Secret values must come from the operator's environment, not source code,
browser storage, command output, GitHub issues or committed environment files.

| Variable | Required value / purpose |
| --- | --- |
| STAGING_DATA_PROFILE | postgres-core-test |
| STAGING_MODE | local (default), or explicitly protected container-local with STAGING_LOCAL_PORT_ONLY=yes |
| STAGING_PG_DSN | Dedicated rideguru_test database AND user, explicit password, localhost/127.0.0.1 only, no service/hostaddr/options; local TLS disabled |
| STAGING_PG_SCHEMA | New unique rg_test_preview_ plus 1–30 lowercase alphanumeric/underscore characters |
| STAGING_PG_REDIS_PORT | Dedicated loopback Redis-compatible test service port |
| STAGING_PG_REDIS_PASSWORD | Separate test cache password (24+ characters) |
| STAGING_PG_PICKUP_KEY | Stable securely random 32-byte key encoded as 64 hex characters |
| STAGING_PG_TEST_PASSWORDS | JSON object for rider_one, rider_two, driver_one, driver_two, each unique 24+ character secret |
| STAGING_PG_STAFF_TEST_PASSWORDS | Optional JSON object with independently configured 24–128 character secrets for `staff_lead`, `staff_support`, `staff_operations`, `staff_treasurer` and `staff_auditor` |

No ordinary SQLite staging password/data-dir, parity RIDEGURU_MODE,
release/proxy flag or ambient libpq PG* settings may be mixed in.

### Protected staff read contract (#228)

Staff mode requires a fresh isolated schema when first enabled. A schema
created with the default four fixtures cannot adopt staff fixtures. Staff
credentials are distinct from the ride accounts and Redis password. Restart
verifies the staff account identities, setup roles and credentials. Canonical
suspension, removal and grant changes persist. All staff actions are read-only.

`GET /admin` serves the staff UI asset when staff mode and the asset are
available. Sign in through `POST /pg-preview/login` with `username` and
`password`. Success returns `role: "staff"` and `csrf`, and sets the same
HttpOnly session cookie used by the passenger and driver apps. Subsequent
same-origin requests use that cookie and `Authorization: Bearer <csrf>`.
Send an empty object to `/pg-preview/logout`. Keep the marker in memory.

Every action below is `POST /pg-preview/<action>` with exactly the listed
top-level keys. Send explicit `null` for unused filters, query objects,
`before`, `after`, `target` or `driver`. Use JSON integers (`limit` 1–100,
`offset` 0–5000), booleans and canonical UUID strings. Nested objects can
omit unused optional keys. Authorization follows the persisted role matrix.

| Action | Required body keys | View |
|---|---|---|
| `staff_session`, `ops_overview` | none | Staff role and capabilities, or operations totals |
| `ops_attention` | `limit` | Operational flags |
| `ops_rides` | `filters`, `limit`, `before` | Ride items, total and next cursor |
| `ops_ride` | `ride_id` | Ride details, reservations, assignments and timeline with truncation flags |
| `ops_drivers`, `ops_riders` | `filters`, `limit`, `after` | People items and next cursor |
| `staff_roster` | `limit`, `after` | Members, next cursor and open requests |
| `staff_audit` | `limit`, `before`, `target` | Audit items and next cursor |
| `support_queue` | `filters`, `limit`, `offset` | Case items, total and offset |
| `support_detail` | `case_id` | Authorized case, messages and holds with truncation flags |
| `compliance_holds` | `driver`, `active_only`, `limit` | List of authorized holds |
| `finance_summary`, `finance_rides`, `finance_drivers`, `finance_exceptions` | `query` | Actual test ledger views |

`ops_rides.filters` allows `status`, `driver`, `rider`, `window_from` and
`window_to` (offset-aware timestamps). `ops_drivers.filters` allows `eligible`.
`ops_riders.filters` is empty. `support_queue.filters` allows `state`, `category`,
`priority`, `owner` (UUID or `me`) and `overdue`. Every finance query allows
`from` and `to` as `YYYY-MM-DD` Houston days. `finance_rides` adds `payment_state`,
`driver`, `limit`, `offset`. `finance_exceptions` adds `code`, `status`, `limit`,
`offset`. Pass cursors back unchanged from the previous `next` value. A 401
means sign in again, a 403 means insufficient access and a 404 can indicate
that a case is outside the session's view.

`ops_overview` adds `compliance_holds`, `drivers_on_hold` and `held_reservations`, which equals `active_holds`. Both of those count `HELD_TEST` reservations, not compliance holds. `ops_drivers` items add `compliance_holds`, `vehicles_dispatchable` and `held_reservations`. Their `eligible_now`, and the overview's `drivers_eligible_now`, apply the canonical `driver_dispatch_blocked` predicate: a driver is eligible now only with at least one ready, verified, unblocked vehicle.

Staff finance shows recorded gross test capture and unallocated funds. Net
earnings and settlement remain unavailable. `finance_drivers` reports if
its item list was capped. Support event payload internals are omitted. Case
messages remain visible only under the canonical case permissions.
A remote DB/cache or unapproved HTTPS is not supported.
Ensure the designated DB already has btree_gist in public. Bootstrap does
not create the extension or adopt unrecognized schemas. A fresh schema
requires an unused matching cache namespace. It runs the existing migration
inventory/checksum validator, provisions stable synthetic rider/driver/vehicle
IDs with canonical account provisioning, then writes an ownership marker
bound to the stable pickup key. On restart it checks the marker, exact fixture
identities/credentials and migrations; no changes to existing credentials,
bookings or eligibility expiry. If initial setup fails before its marker,
the schema is intentionally unrecognized: inspect the isolated schema;
use a new unique schema after correcting the configuration, never blindly
drop or adopt it. Driver and vehicle eligibility is bounded to 30 days.
Redis is checked before boot. After boot DB-only readiness returns unavailable
on DB failure, while cache loss degrades discovery without interfering with
durable post-hold commands.

## Workbench

web/postgres-preview.html is the workbench served at / and /app by the
explicit PostgreSQL core-test profile. With the isolated local services and
environment above, run python staging.py, then open the configured loopback
origin in separate browser profiles (or regular and private windows). Sign
into different test accounts. No Expo bundle is needed for this profile;
the SQLite preview retains its existing locked Expo asset requirement.
1. Passenger creates a fixture pickup request with a future start.
2. Driver enables consent and publishes a catalog location. Passenger finds
   drivers. Driver refreshes invitations and selects the ride, sends a fare
   offer. Invitation/online leases are short; refresh consent before discovery
   if needed.
3. Passenger refreshes, selects the offer and reserves. Test authorization
   persists independently. Driver refreshes, selects a ready vehicle, assigns,
   then marks arrived.
4. Passenger issues the PIN near the pickup window and tells the assigned
   driver. Driver waits until the start window, enters PIN and starts.
5. Driver completes; the test capture journal uses committed completion
   terms. Passenger checks completion/payment status and history. The workbench
   labels UNCONFIRMED_TEST instead of inventing payment success and permits
   same-key retry in the active page. A page reload resets the in-memory CSRF
   marker and operation keys; sign in again. No browser session-token/secret
   storage or real charges. This is not the full rider/driver/admin app.

### Driver active ride recovery

POST /pg-preview/driver_current_rides accepts exactly a bounded limit
(1–32) from an authenticated driver session. It returns current unexpired
offers plus held bookings only. Held bookings sort first, then pickup time
and ride ID; truncated=true indicates more than the requested limit.
Each row uses the same redacted shape as driver_ride: ride_id, status,
version, start/end, seats, pickup, fare_cents, currency, synthetic.
The fare belongs only to the signed-in driver's active offer or reservation,
or is null before an offer. Released, replaced, expired or completed rides
are excluded from the current list. An explicitly addressed completed ride
remains readable only by its completing driver. No cache/routing call, write,
caller-supplied driver ID, passenger contact or historical earnings summary.
Driver UI can recover active bookings after sign-in; closed-trip/history,
drop-off, business and admin parity remain follow-up scope.

Health exposes only ready/unavailable and the synthetic marker, not schema,
credentials, ride data or endpoints. All HTTP actions must be routed through
this adapter in this profile; do not expose SQLite routes.

## Acceptance and remaining gates

Tests cover strict configuration, real disposable PostgreSQL/Redis fixture
bootstrap/restart, rejected foreign schema/cache namespace, scoped sessions,
loopback HTTP with the actual staging server and Handler, synthetic trip
completion and balanced journal, and no Redis calls post-hold. A separate
subprocess test starts actual staging.py, checks fail-closed startup,
workbench and health routes, persistent ride history and same-key replay
across process restart. Browser execution and Docker/deployed image
validation remain distinct gates. Docker packaging still needs reviewed
build-context allowlisting of the pinned PostgreSQL/Redis requirements;
do not loosen the context allowlist or treat local profile success as
approval for Railway HTTPS or remote service access. No production providers or real personal data are
enabled. No Railway operation is authorized by this document.

### Driver dashboard contract (#221 increment A)

`POST /pg-preview/driver_dashboard` uses the same HttpOnly cookie, per-session
CSRF marker and protected local-only transport as other core profile actions.
Send exactly `{"closed_limit":10,"closed_before":null}` on the first page (limit
1–50), then use the returned `closed_next` string as `closed_before`. An invalid
cursor or additional field is refused. It uses the session's driver; no role,
driver ID or payment assertion is supplied by the caller. Passenger, revoked
or invalid sessions cannot access the dashboard.

The existing dashboard profile, vehicles, invitations, offers, schedule, closed,
closed_next and counts are returned in one consistent read-only PostgreSQL
snapshot. Each closed reservation additionally includes `payment_status` (or
null), `captured_gross_cents` (or null), and `currency` (or null). Only the same
completed reservation's captured test authorization and matching immutable
journal can supply gross cents; released/canceled/unconfirmed records never
count. No provider references, rider identity, new Redis access or live payment.
Do not describe loaded-page gross captured test fares as net driver earnings,
payout, or all-time totals. Vehicle status is read-only; the durable availability
window is not a Redis online lease. Default console read callers retain their
original shape and do not join payment tables.

### Driver and passenger business actions (#221 increment B)

All are POST /pg-preview/<action>, with the same protected local-only cookie,
CSRF, Origin, bounds and no-store response. Send **exactly** the fields below,
including an explicit null for a first-page customer cursor. Every mutation
uses a UUID idempotency key. The target driver or rider reference is a resource
identifier, never the acting identity; the canonical repository derives and
checks actor, role, ownership and concurrency from the session. No client
role, capability, token, payment or location evidence field is accepted.
Canonical business rules and ride creation remain shared with dispatch.

| Driver-only action | Exact request fields |
|---|---|
| business | empty object |
| configure | key, expected_version (0 for initial setup), body |
| issue_code | key, hours (1–168) |
| customers | limit (1–50), after (null or rider UUID from next_after) |
| remove_customer | key, rider, expected_version |
| set_note | key, rider, expected_version, note (0–200 characters) |
| propose | key, rider, start, end, seats, fare_cents |
| withdraw | key, proposal, version |
| upcoming | limit (1–50) |
| proposals | empty object |

| Passenger-only action | Exact request fields |
|---|---|
| join | key, code, consent (literal true required) |
| leave | key, driver |
| prefer | key, ride, version, driver, policy (ONLY or FIRST) |
| answer | key, proposal, version, accept (JSON boolean) |
| my_drivers | empty object |
| passenger_proposals | empty object |

Settings body is exactly name, booking_days (1–7), notice_minutes (30–1440),
buffer_minutes (0–60), max_rides_per_day (1–20), marketplace (OWN_ONLY or
FILL_GAPS), workdays (distinct integers 0–6, at least one), day_start and
day_end (HH:MM; start before end, Houston business-time rules). Use actual
server versions, integer seats 1–6, integer fare cents 1–1000000, aware ISO
timestamps; canonical window, notice, conflict and compliance gates still apply.

Responses are the existing repository's scoped models. The issue_code response
contains the one-time code only on first successful invocation. A same-key
replay reports replayed without a code; do not invent, persist or log one.
Join requires explicit consent. Configure, remove, note, withdraw, prefer and
answer reject stale versions. Propose is not a booking; only the intended
passenger's confirmed answer creates one canonical REQUESTED ride, with ONLY
preference, idempotently. Show proposal status and existing ride ID, never
claim a hold, assignment, or captured payment that is not present. A confirmed
request still needs its catalog pickup and the normal offer/hold workflow.
Proposals for each role use fixed server-selected role and expose no private
helper fields to browsers, even on idempotent replay. Unknown business error
details are reduced to a generic rejection. Existing domain codes convey
version, code consent/expiry/reuse, ownership, scheduling and retry conflicts;
rate-limited joins return 429. No new Redis calls, provider, migration, SQL
command, admin route, AI action, or production enablement.


### Explicit passenger browser acceptance (development only)

The existing combined-service HTTP test suite remains unchanged in discovery.
Run the explicit real browser method with the existing isolated PostgreSQL
and disposable Redis settings and Playwright/Chromium installed:

```sh
PYTHONPATH=tests RIDEGURU_REQUIRE_PG_TESTS=1 RIDEGURU_REQUIRE_REDIS_TESTS=1 \
  python -m unittest -v test_pg_redis_preview_http.PassengerBrowserAcceptance.browser_passenger_recovery
```

Set RIDEGURU_TEST_CHROMIUM_BIN only when using a separately installed local
Chromium executable; otherwise Playwright uses its own installed Chromium.
The test uses two viewports (1280×900 and 390×844), a fresh synthetic schema
for each, and independent passenger, driver and other-passenger browser
contexts. It verifies the real UI request/discovery/offer/hold path,
cross-account history and detail denial, logout/sign-in history recovery,
cancellation, no Redis discovery after hold, durable canceled ride and
reservation, simulated authorization and no capture. It blocks nonlocal
browser requests and checks narrow-screen overflow and JS errors. No fake
API response, live GPS, real payment, or production data.

This is a protected workbench acceptance slice, not the separate Claude
driver UI or full passenger app. Full completion/PIN/journal is already
covered by actual HTTP tests; the full role-specific browser journey and
mandatory real-service browser job remain coordinated with #215. Browser
execution requires both real services and a browser; compile or discovery
alone is not a pass. No CI workflow or deployment changes are made here.


### Passenger workbench follow-up (#202)

The protected passenger view loads the most recent server-owned rides at
sign-in. A passenger can select a ride to resume it; refresh and new
request/cancel actions update the recent-ride list. Guidance is derived from
the current ride status and the exact server-returned offers; the selected
offer displays its amount, currency and expiry, not a fabricated route
quote. Reservation remains disabled until a current listed offer is chosen.
Changing a ride ID or clearing the selected ride invalidates the old action
context immediately; a failed lookup hides stale ride details, PIN and
payment evidence instead of enabling old-ride actions. Payment results are
not carried across a changed ride/version/status; a failed payment request
is labeled unconfirmed and the existing same-command retry context is kept.
The passenger browser acceptance method also exercises automatic history
loading, selection/amount, invalid replacement ID, and canceled-payment
display. No new server command, provider, database table, UI route or
deployment change; drop-off, live maps, real payment and other unsupported
parity functions remain outside this bounded workbench.


### Passenger receipt

Reading completion uses only the existing owner-scoped completion_status.
The receipt verifies that the returned ride and version match the visible
completed ride, the record is explicitly synthetic, and timestamp, fare and
currency are valid. It shows the stored completion instant, agreed fare and
actual test payment state. It distinguishes a recorded simulated capture
from an unconfirmed capture; it does not invent a charge or tax invoice.
A changed ride or sign-out clears all receipt details, including hidden
text. Read errors clear the previous receipt and give an actionable
unavailable state. The explicit passenger browser test now creates a
second completed ride using existing canonical commands on real PG/Redis,
reads its receipt after re-login, asserts balanced journal rows and checks
that changing back to the canceled ride clears the receipt. It does not
stub a response or write artificial rows into database tables.

### Passenger business UI (#221 B, protected profile)

The passenger test app loads connected businesses and role-scoped proposals on
sign-in and on explicit refresh. A one-time code requires checked consent, is
cleared after submission and is never retained in the browser retry map,
local/session storage, or URL. Leave, preference and proposal decisions require
explicit confirmation. Only a confirmed proposal with its server ride ID
opens a REQUESTED ride; the passenger chooses a fixture pickup and dispatch
mode before discovering drivers. The proposed fare is not an accepted offer,
assignment or payment. Preference is set once using the loaded ride version
and connected driver's server ID; the existing ride read does not expose
stored preference details, so after re-login the UI does not claim a stored
preference except where a confirmed proposal supplies it. Existing business
rules remain authoritative. Response uncertainty is shown as an error; refresh
the server data before another action.

The existing explicit `PassengerBrowserAcceptance.browser_passenger_recovery`
selector also checks code consent/reuse, cross-passenger isolation, confirmation
and decline, proposal pickup, preference, re-login, leave, and durable state at
desktop and 390px. The driver fixture is configured through real canonical
commands, with no mocked passenger API. Confirmed and preference-only requests
must have no reservation or payment capture.


## Driver parity: decline and online status (#229 A)

Two exact-session POST commands (existing Host/Origin/cookie/CSRF rules):
- `decline_invitation {key,ride_id,version}`: returns
  `{ride_id,version,status:"DECLINED",declined_at,synthetic:true}`.
  Current REQUESTED invitation only, before a bid, not a withdrawal or a
  cancellation. Replaying the same command key returns its original receipt.
  Migration 012 preserves invitation/provenance and audit history; DB locks
  and constraints protect the offer-vs-decline race. Other eligible drivers
  and fresh ride versions remain independent. The driver invitation, detail,
  current-rides and dashboard reads exclude the declined triple.
- `driver_online_status {}`: returns `{state,epoch,online_until,consent_until,
  publication,published_until,as_of,synthetic}` with nullable timestamps/epoch.
  `OFFLINE` means no valid lease; `UNAVAILABLE` means eligibility/availability
  or vehicle/compliance gates fail; `BUSY` means held/in-progress.
  `ACTIVE_LEASE` is durable authority only; show an online/publication
  confirmation **only** for `publication:"CONFIRMED"` up to
  `published_until`. Otherwise `UNKNOWN` is truthful: missing, stale, wrong
  epoch or unavailable cache. Inactive states have `NOT_APPLICABLE` and no
  confirmed publication. Explicit refresh only, no polling, no coordinates,
  cache writes, discovery scans or cache access for inactive/held trips.
  A current authenticated driver is rechecked after the bounded Redis read.
No real location/contact or payout functionality is implied. The dependent
browser screens are a separate Claude integration and must be tested against
the actual PostgreSQL/Redis service and reviewed together before release.

## Fixture destination and assigned-passenger readiness (#229 B)

The protected passenger workbench can choose a fixture drop-off when creating a
request or save one on an existing REQUESTED ride before any invitation.
Older rides may have no destination; the UI says **Unavailable** rather than
inventing a route. No exact addresses, external map/provider, GPS, location
sharing or route estimates are introduced. Pickup/discovery and payment rules
remain unchanged. Migration 013 adds an immutable catalog itinerary keyed to
the canonical ride, plus one latest readiness record per immutable assignment.

Two exact protected POST actions use the existing cookie/CSRF/session checks:

- `set_dropoff {key,ride_id,version,dropoff}` returns
  `{ride_id,version,dropoff,synthetic:true}`. Passenger owns the current
  REQUESTED ride; drop-off may be saved once before any invitation. The same
  command key replays the prior receipt, not a current-state assertion.
- `set_readiness {key,ride_id,version,state}` returns
  `{ride_id,version,state,updated_at,synthetic:true}`. The only states are
  COMING_OUT and AT_CAR. Only the owning passenger on a held, assigned or
  arrived ride with a current immutable assignment can submit. Readiness is
  scoped to the exact reservation and ride version. Arrival changes the
  version, so readiness becomes UNKNOWN until confirmed again. Release,
  cancellation, start and completion revoke the visible context. An
  idempotent replay is historical; refresh the ride for current status.
  No readiness action marks the driver arrived, confirms a PIN, starts the
  ride, or changes payment or discovery authority. Only the rider explicitly
  submits a readiness state; no inference or automatic tracking.

Read shapes are additive in the protected profile:

- Passenger ride: `dropoff` (catalog or null), `dropoff_editable` (boolean),
  `readiness` (UNKNOWN/COMING_OUT/AT_CAR or null outside current assignment),
  `readiness_updated_at` (nullable).
- Driver invitation: coarse `dropoff` (nullable), no readiness/contact.
- Driver detail/current/assignment: `dropoff`, `readiness`,
  `readiness_updated_at`, `contact_alias`, `navigation_target`.
  An authorized held assignment in ASSIGNED_TEST may receive
  `{kind:"PICKUP",catalog:"IAH"}`, and only IN_PROGRESS_TEST may receive
  `{kind:"DROPOFF",catalog:"Katy"}` for a recorded destination.
  Otherwise navigation_target is null, including when the drop-off is
  unavailable. Caller must explicitly open a local fixture handoff; do not
  use real map links, coordinates, telemetry or polling. Only current
  ASSIGNED_TEST/ARRIVED_TEST drivers see the synthetic literal contact alias
  "Test passenger (no contact relay)" plus current-version readiness. No
  phone, email, callable relay, personal identity or provider integration.
  Completed driver detail does not expose new destination/readiness/contact.
  The passenger's own ride history can still show their catalog destination.
  The protected assignment read rechecks current reservation/version and
  authenticated role before enriching the canonical result.

The passenger workbench displays destination and readiness from service reads,
allows explicit changes in the permitted phase, and resets on new version.
Driver UI/explicit navigation handoff and its actual Chromium acceptance are
owned by the driver contributor. These are synthetic workflows, not a live
navigation or communication service.
