# Protected PostgreSQL + Redis core-test preview (#202)

This is a narrow **synthetic local core test**, not the production-parity
STAGING runtime defined by #177. It is not a Railway release or approval
to change existing services. The default SQLite preview is separate; no
fallback or dual writes. Two passengers and two drivers, no reviewer/admin.
Existing SQLite features are not automatically PostgreSQL parity.

## Startup contract

The owned open_preview_runtime(env) factory validates startup-only
configuration and returns a ready composition, with no listener. The actual
staging entrypoint must select it before SQLite provisioning; that shared-file
change requires coordination. The owned serve_preview_request(handler, runtime)
adapter uses the existing staging Handler's Host/Origin checks, budget,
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

No ordinary SQLite staging password/data-dir, parity RIDEGURU_MODE,
release/proxy flag or ambient libpq PG* settings may be mixed in.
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

web/postgres-preview.html is a functional workbench for this adapter. It is
not yet wired into the repository's default entrypoint. When integrated,
open the local PG profile in separate browser profiles (or regular and
private windows) and sign into different test accounts.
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

Health exposes only ready/unavailable and the synthetic marker, not schema,
credentials, ride data or endpoints. All HTTP actions must be routed through
this adapter in this profile; do not expose SQLite routes.

## Acceptance and remaining gates

Tests cover strict configuration, real disposable PostgreSQL/Redis fixture
bootstrap/restart, rejected foreign schema/cache namespace, scoped sessions,
loopback HTTP with the real staging Handler boundary, synthetic trip
completion and balanced journal, and no Redis calls post-hold. The HTTP
test uses a test listener harness, not the existing staging main. Browser
execution, shared entrypoint and Docker integration, unchanged SQLite
regression, deployed image validation and separately reviewed Railway release
remain distinct gates. No production providers or real personal data are
enabled. No Railway operation is authorized by this document.
