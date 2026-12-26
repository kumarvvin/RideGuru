# Protected synthetic staging (#163)

**Development only. Not a public release, not production, not approved for Railway deployment.** No real people, addresses, GPS, documents, calls, payments or live rides. The existing local server commands and restrictions are unchanged. This is an isolated single-process HTTP adapter over the authenticated synthetic SQLite domain, not a proxy to either local server.

## Build and local trial

From a clean checkout on a machine with Docker:

```sh
docker build --pull -t rideguru:staging .
docker image inspect rideguru:staging --format '{{.Config.User}} {{.Size}}'
docker run --rm --entrypoint python rideguru:staging --version
docker run --rm --entrypoint sh rideguru:staging -c 'id; test ! -d /app/mobile/node_modules; ! command -v node; test -f /app/mobile/dist/index.html'
```

The Dockerfile pins Node 24.12.0 and Python 3.12.12 patch tags (not image digests; verify availability/security and record immutable digests before release). It uses the committed npm lock with `npm ci --legacy-peer-deps`, exports only web assets, and copies only application and generated assets into the nonroot Python runtime. No production Python dependency is required by the allowed synthetic path; SQLite and zoneinfo are standard library modules and Debian includes timezone data. No build arguments or tokens. Inspect image history, layers, SBOM/dependency vulnerabilities and secret scans independently before release. OCI image build, exact pinned versions and final image inspection are **not yet verified in the development environment** (no Docker CLI/daemon).

Generate four distinct disposable tester passwords **on your machine**. This example uses a private temporary env file; keep it outside the checkout and never share or commit it.

```sh
umask 077
python -c 'import json,secrets; print("STAGING_TEST_PASSWORDS="+json.dumps({n:secrets.token_urlsafe(32) for n in ("test-rider","test-rider-two","test-driver","test-admin")},separators=(",",":")))' > /tmp/rideguru-staging.env
docker volume create rideguru-staging-local
docker run --rm --name rideguru-staging --env-file /tmp/rideguru-staging.env \
  -e STAGING_MODE=container-local -e STAGING_LOCAL_PORT_ONLY=yes \
  -e PORT=8080 -e STAGING_HOST=127.0.0.1:8090 \
  -p 127.0.0.1:8090:8080 -v rideguru-staging-local:/data rideguru:staging
```

Do **not** use `-p 8090:8080` without the loopback address, LAN forwarding, a tunnel or a public domain. The explicit container-local mode binds all container interfaces solely to support the host's loopback port mapping; the process cannot prove the host's port-publishing/firewall policy. Never use this mode on Railway. The default local mode binds only 127.0.0.1. Host matching is not a substitute for network isolation.

Open http://127.0.0.1:8090/app in a desktop browser and /mobile in a separate isolated browser profile or private session. Use separate profiles for the rider, driver and reviewer (one cookie per origin; changing roles in another tab revokes the old session). Reviewer signs into /app, opens /admin for the reports, or /community for legacy synthetic driver approval. Approve the driver's submitted sample documents before accepting a ride. Choose only catalog places. Ask for offers, bid, authorize simulated checkout, mark on the way/arrived, check the sample identity, issue PIN, start after pickup time, complete and tip. Many optional workflows (real providers, registration, location writes, arbitrary addresses, VIN, links, direct payment, team changes, notes and other personal-data entry) are refused by the allowlist rather than enabled.

Stop with `docker stop rideguru-staging`. For reset, after confirmation and after stopping, remove *only* the disposable staging volume and recreate it. The first-run marker, DB and password configuration must match; changing passwords requires a new staging data directory (no credential migration or external user import). Back up the named staging volume **while stopped** using a private local copy that includes the marker and DB; protect credentials and synthetic audit data. Restore only to a separate stopped staging volume with matching credentials; review restore before restart. Sessions revoked on restart. Never mount a local demo or pilot database. No mounted volume means data disappears with the container. No multi-replica operation or shared volume.

Without Docker, the exact source build/run uses:

```sh
cd mobile
npm ci --legacy-peer-deps --no-audit --no-fund
CI=1 EXPO_NO_TELEMETRY=1 npm run export:web
npm run typecheck
cd ..
# POSIX: load the generated private secrets without printing them.
export STAGING_TEST_PASSWORDS="$(sed 's/^STAGING_TEST_PASSWORDS=//' /tmp/rideguru-staging.env)"
PORT=8090 STAGING_DATA_DIR=/tmp/rideguru-synthetic-preview python staging.py
# From another terminal: curl --fail http://127.0.0.1:8090/health
```

To stop source mode use Ctrl+C (or SIGTERM). Never log the environment. Delete the temporary secret file when done, unless retaining it securely for the test volume. Default PORT is 8080. /health exposes only readiness, not records.

## Release candidate configuration on Railway — instructions only

Railway detects a root `Dockerfile` and uses its CMD. For existing Config as Code services, root `railway.toml` requests Dockerfile, command, one replica, 60-second HTTP health check, and no restart loop. **Railway's current documentation says legacy Config as Code is deprecated, unavailable to new services, and existing use is due to stop January 1, 2027.** Therefore do not depend on this file alone. After separate authorized review, configure the same settings explicitly in the dashboard or propose a separately reviewed migration to Railway infrastructure as code. Check platform documentation again at deployment time.

After approval **only**: disconnect/disable auto deploy on main until an immutable staging commit is approved; select the approved commit/branch in the isolated service; root directory /, Dockerfile path Dockerfile, start command `python staging.py`, one replica, health path /health and timeout 60 seconds, restart policy Never. Railway injects PORT. Use a single private dedicated volume at /data or explicitly disposable state. Configure the four test secrets as sealed runtime variables, never build variables or issue comments.

Before even enabling network mode, independently demonstrate the authenticated TLS termination and source address isolation of the actual ingress. The candidate `https-proxy` mode verifies one exact host, one explicit narrow private proxy CIDR (IPv4 /24 or narrower, IPv6 /64 or narrower), a trusted source connection, and an exact `X-Forwarded-Proto: https`. Reject forwarded host, forwarded path, ambiguous forwarding and direct insecure traffic. X-Forwarded-For is not trusted for identity or rate limits. Railway health probe host is allowed only for the health path and trusted source; actual proxy source, header normalization and health probe behavior are **not validated**. If Railway cannot provide this boundary, stop: do not broaden CIDR or relax checks. No domain creation or external traffic until review. Configure `STAGING_MODE=https-proxy`, `STAGING_HOST` to the exact approved host, `STAGING_PROXY_CIDR` to the verified ingress network and `STAGING_RELEASE_APPROVED=reviewed-protected-preview` **only if the release steward explicitly authorizes the independently reviewed immutable image**. This flag is a configuration interlock, not independent authorization. Do not enter real data, even in protected staging.

Resource assumption for an initial 1–4 internal testers: single replica, 0.5–1 vCPU and 512 MiB–1 GiB RAM, up to 1 GiB storage, no paid providers; not measured or priced. Set Railway budget/limits and review current usage pricing before any paid deployment. Never assume free hosting or use the earlier $100 budget as approval. If health or access checks fail: stop deployment, remove/disconnect public access if present, stop service, restore the last approved immutable image or the stopped isolated snapshot, verify storage continuity and revoked sessions, then seek review. Do not fall back to exposing a local server. No external project changes made in this PR.

Official references: https://docs.railway.com/config-as-code ; https://docs.railway.com/deployments/healthchecks ; https://railway.com/guides/deploy-scale-docker-containers-railway (checked December 22, 2026).

## Railway edge values, measured December 24, 2026 (#200)

These values come from the Railway Test Env, using Railway's own network-flow and HTTP logs and a short probe that logged only peer addresses and header names:
- **Proxy source address:** Railway's edge proxy reaches the container on IPv4 from `100.64.0.x`. That is shared address space (RFC 6598): not routable from the internet, but Python doesn't count it as "private". Use `STAGING_PROXY_CIDR=100.64.0.0/24`. Railway's network flows show the same connections arriving from IPv6 `fd12:0:8:0::/64`, but the server listens on IPv4, so it sees the `100.64.0.x` address.
- **Headers:** the edge sends `X-Forwarded-Proto: https`, `X-Forwarded-For`, `X-Real-Ip` and `X-Forwarded-Host`. `X-Forwarded-Host` always equals `Host`, and it is accepted only as one copy naming the configured host. `X-Forwarded-For` and `X-Real-Ip` are never used for identity.
- **Accepted proxy ranges:** private ranges, and sub-networks of `100.64.0.0/10`, /24 or narrower. Anything wider, or a public range, is still refused at startup.
- **Railway dashboard:** this works only with the service's own builder set to Dockerfile and its start command set to `python staging.py`. New services ignore `railway.toml`.
- **If Railway changes these values,** the site fails closed with 403s. Measure again before changing anything.

## Railway private network: `railway-edge` (#253)

The `https-proxy` model above trusts a proxy address range and forwarded headers. On Railway that
trust can't be established: the edge's peer range isn't published or stable, and peers on the
private network reach the app without the edge's header handling. So the protected PostgreSQL
profile on Railway uses a different boundary. The application authenticates every request itself,
and no decision depends on a client address or a forwarded header.

**Configuration.** `STAGING_MODE=railway-edge` and `STAGING_PG_NETWORK=railway-private` are only valid
together, and only with `STAGING_DATA_PROFILE=postgres-core-test`; the SQLite profile is never served
this way. Startup refuses:
- `STAGING_PROXY_CIDR`, `STAGING_LOCAL_PORT_ONLY`, `RIDEGURU_MODE`, `PRODUCTION_ENABLED`, any `PG*`
  variable and the SQLite profile's settings
- a Railway environment name that is missing or contains `prod` (any case)
- a missing or wrong release interlock: `STAGING_RELEASE_APPROVED=reviewed-protected-preview` and
  `STAGING_RELEASE_COMMIT`, 40 lowercase hex, equal to the running `RAILWAY_GIT_COMMIT_SHA`. A deploy
  of any other commit, or one not built from GitHub, does not start
- an access code (`STAGING_ACCESS_CODE`) shorter than 32 or longer than 128 characters, with spaces
  or non-ASCII characters, with fewer than 16 different characters, or equal to any other secret

The loopback profile (`local`, `container-local`) is unchanged and refuses all of the new settings.

**Ingress gate** (`backend/staging_gate.py`). Every request except `GET /health` and the gate page
needs the `__Host-rg_gate` cookie (HttpOnly, Secure, SameSite=Strict, Path=/). The cookie is
`v1.<expiry>.<nonce>.<mac>`: an HMAC-SHA256 over the exact host, the expiry and a random nonce, under
a key derived from the access code. It lasts at most 12 hours, and changing the access code revokes
every gate at once. The check runs before any session lookup, body parsing, database or Redis access.
Without it, pages get the gate page (401) and everything else gets 401 `{"error":"GATE_REQUIRED"}`.
`POST /gate`:
- takes a form body of at most 256 bytes, with exactly one `code` field
- is subject to the exact Host and Origin checks and the cross-site fetch refusal
- is compared in constant time
- shares the global sign-in budget (20 a minute)
- gives one answer for every wrong code and logs nothing

The gate is in addition to the existing sign-in, session cookie, CSRF marker and role checks, not a
replacement for them.

**Headers.** The exact `Host` is still required, except on `/health`, which answers any Host because
Railway's health check uses its own. `X-Forwarded-*` and `Forwarded` are neither required nor
read: a request with spoofed copies gets exactly the same answer as one without them. TLS is
Railway's; the app sends HSTS and uses the `__Host-`, Secure cookies.

**PostgreSQL and Redis.**
- Hosts must match `^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.railway\.internal$`, with no IP
  literals, public proxies or multiple hosts. Each name is resolved once at startup, every answer must
  be private (10/8, 172.16/12, 192.168/16, 100.64/10 or fc00::/7), and the connection is pinned to the
  resolved address.
- PostgreSQL: database and user exactly `rideguru_test`, `sslmode` `require` (the default) or
  `disable`, never `prefer` or `allow`. The connected role must have no superuser, create-role,
  create-database, replication or bypass-RLS rights.
- Redis must refuse an unauthenticated PING, and then answer with the password.

**Readiness.** `/health` returns only `{"status","synthetic"}`, with 200 when the schema marker, the
exact shipped migration set, the exact fixture accounts and a Redis PING (2-second timeout) all pass,
and 503 otherwise. One real check runs at most every 2 seconds, and other requests get the cached
answer.

**Residual risks** (the scope approval requires independent security review of these):
- **DNS trust.** Private addresses are checked against Railway's resolver at startup. An attacker
  who controls that resolver, or another service in the same project, is inside the trust boundary.
- **TLS to PostgreSQL is not verified.** `sslmode=require` encrypts but does not authenticate the
  server: there is no CA to pin for Railway's generated certificate. Its protection rests on the
  private network.
- **Gate flooding.** The gate and `/health` are public. The global sign-in budget means a flood of
  wrong codes can lock out real testers' gate and sign-in attempts until it stops. It cannot reveal
  the code or reach data. With 12 connection slots and a 5-second socket timeout, a determined flood
  can also deny service. Railway's edge does not filter this. This is test staging only, not
  internet-grade.
- **`/health` is unauthenticated.** It reveals only whether the service is ready.
- **Sharing.** The access code is shared out of band, and anyone holding it reaches the sign-in page.
  It is not identity. Testers still need a fixture account's password.

Tests: `tests/test_pg_redis_railway_boundary.py`.

## Security boundary and review gates

- Explicit four named synthetic accounts with independently supplied high-entropy passwords, preprovisioned on startup; domain's server-side hashed session store and role/resource checks. Session credential is HttpOnly, SameSite=Strict and Secure with HTTPS. The client receives only an HMAC marker tied to that cookie/process; APIs require both. No public API routes except login and minimal readiness. Public login shells/static synthetic assets contain no user/ride data; admin page and APIs require reviewer identity.
- Exact Host and Origin, require Origin for state-changing requests, reject demo/role headers, duplicate security headers, cross-site fetch and unsafe forwarding; no external redirects. Response CSP restricts remote resources, permissions policy disables GPS/camera/microphone/payment. Explicit fixed catalog; no real geocoder, OSRM, VIN or identity/provider calls, no external payment calls; simulated receipt/tip only. Container deployment should independently enforce egress deny. Do not represent CSP or allowlisting as full isolation.
- Max 12 concurrent connections, 5-second socket timeout, 16 KB JSON body, 2 KB target, global API and login budgets plus domain login budget. Single-process bounded preview only; not an internet-grade reverse proxy/WAF, high-availability server, or resilient multi-tenant platform. Rate limits reset on restart and can be exhausted by malicious traffic. TLS termination, ingress rate limits and abuse response are release gates.
- No request/header/credential logging; failures logged generically. SQLite single replica, no encryption-at-rest claim, no real data, no migration from production/pilot. Account and ride-state business rules remain the existing local simulator; no operational or paid rides.

Review checklist: independently build OCI from clean checkout, record base digests, inspect user and layers, scan image/dependencies, confirm no secrets, run local custom PORT/health/SIGTERM/reset/restore; verify desktop and actual iPhone/browser full flow including maps, separate roles, resource ownership, cookie and CSRF, unauthenticated/direct API, malformed/oversized requests, proxy/host mismatch and disabled adapter paths. Require independent security and two qualified critical PR reviews, verified CI against final SHA, owner approval of budget/release and validated ingress before public access. Never approve or deploy based on this document alone.

## Evidence commands

```sh
python -m unittest discover -s tests -p test_staging.py -v
python -m unittest discover -s tests -v
node scripts/review_ui_logic.cjs
python scripts/community_smoke.py
python scripts/community_journey_smoke.py
python scripts/pilot_first_ride_smoke.py
python scripts/pilot_return_route_smoke.py
# With local Playwright Chromium and already-exported mobile/dist:
python scripts/staging_browser_smoke.py
```

The protected HTTP test executes onboarding, review, availability, fixture search/quote, booking, offer, checkout, arrival, PIN failure/success, trip completion, captured simulated payment, tip and admin journal. Negative tests cover missing/invalid config, wrong password, missing/wrong session, wrong origin/host, role/path impersonation, provider/VIN/GPS denial, cross-account ride access, logout, rates and local DB isolation. Browser script tests desktop and mobile viewport login; a real iPhone and Railway are separate gates. See PR evidence for actual test outcomes.
