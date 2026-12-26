# Protected Railway test deployment kit (#250): preparation only

**Nothing here has been deployed or provisioned.** This kit describes and tests how a *protected
test* copy of the PostgreSQL + Redis runtime would run on Railway. It runs synthetic accounts only. It
has no public sign-up, no real payments and no production operations, and the #177 production hard
stop is unchanged. Deploying needs every gate below.

## Gates (all required before any deployment)

| Gate | What | State |
|---|---|---|
| G1 | **Runtime boundary change, security-reviewed: #253 (revision 2, scope approved).** The #253 PR adds `STAGING_PG_NETWORK=railway-private` with a new `STAGING_MODE=railway-edge`; without it the protected profile accepts only loopback PostgreSQL and Redis in `local`/`container-local` mode:<br>- authenticated ingress: an HMAC gate cookie from an owner-shared access code, checked before any data access<br>- no trust in client addresses or forwarded headers, and **no CIDR**<br>- PostgreSQL and Redis only at `*.railway.internal`, resolving only to private addresses<br>- a least-privilege `rideguru_test` role<br>- Redis that requires auth<br>- readiness that covers Redis and migrations<br>- a release interlock bound to the exact reviewed commit<br>See "Railway private network" in [docs/PROTECTED_STAGING.md](../../docs/PROTECTED_STAGING.md) | Implemented in the #253 PR; needs the required independent security review (DNS/TLS and gate-flooding residuals) and merge |
| G2 | Owner authorization of paid resources (two databases, a volume, the app) and of the deployment itself | Not given |
| G3 | The maintainer CI change on #210 (browser journeys mandatory) | Prepared; awaiting a maintainer |
| G4 | Independent review and merge of the V1 queue into `main`: #254 (trip tracking, #249) → #255 (this kit, #250) → the #253 PR. #241–#248 are merged. (#251 and #252 were merged into a feature branch, not `main`; #254 and #255 recover them) | In review |

## Deployment runbook (only after G1–G4; nothing here is authorized yet)

The variables marked † come with the #253 PR. Until it is merged, startup refuses this configuration by design.

1. **Owner authorizes in writing on #210:** the Railway project and environment (its name must not contain `prod`), the paid resources, and the release steward.
2. **Create services:**
   - PostgreSQL 16 (`postgres-ssl`) and Redis 7, with **no public TCP proxy** on either.
   - The app service from this repository, with 1 replica, a volume at `/data` and **no domain yet**.
3. **Create the least-privilege role and database once.** In the PostgreSQL service shell (`railway connect` or its console), with a generated password of 24–128 characters:
   ```sql
   CREATE ROLE rideguru_test LOGIN PASSWORD '<generated>' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
   CREATE DATABASE rideguru_test OWNER rideguru_test;
   \c rideguru_test
   CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public;
   ```
   Migration 001 needs `btree_gist`, and the non-superuser role cannot create it itself.
4. **App variables**, entered by the owner (values are never pasted into chat or issues):
   - `STAGING_DATA_PROFILE=postgres-core-test`
   - `STAGING_MODE=railway-edge` †
   - `STAGING_PG_NETWORK=railway-private` †
   - `STAGING_HOST=<the generated domain>`
   - `STAGING_ACCESS_CODE` †: a generated code of 32–128 printable characters, no spaces, at least 16 different characters, distinct from every other secret, shared with testers out of band (`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`). Changing it signs every tester out of the gate. **Never set `STAGING_PROXY_CIDR`; startup refuses it**
   - `STAGING_PG_SCHEMA=rg_test_preview_<name>`
   - `STAGING_PG_DSN=host=<postgres>.railway.internal port=5432 dbname=rideguru_test user=rideguru_test password=<generated> sslmode=require`
   - `STAGING_PG_REDIS_HOST=<redis>.railway.internal` † and `STAGING_PG_REDIS_PORT=6379`
   - `STAGING_PG_REDIS_PASSWORD`: a reference to the Redis service's password
   - `STAGING_PG_PICKUP_KEY`, `STAGING_PG_TEST_PASSWORDS` and optionally `STAGING_PG_STAFF_TEST_PASSWORDS`
   - `RIDEGURU_MAP_DATA_DIR=/data/houston-map`
5. **Install the map** on the volume (see above) and check that `dataset_id` is `e2b49204fc7245768d568c8757baff08`.
6. **Generate the domain.** No edge address range is needed or trusted. Confirm that, without the gate cookie, every path except `/health` and the gate page is refused, both through the domain and from a private-network peer. If not, **stop**.
7. **Release interlock** (the release steward, per exact commit): `STAGING_RELEASE_APPROVED=reviewed-protected-preview` and `STAGING_RELEASE_COMMIT=<40-hex reviewed commit>` †. A deployment of any other commit refuses to start.
8. **Verify:**
   - The Railway health check on `/health` passes.
   - `smoke.py --base https://<domain> --expect-dataset e2b49204fc7245768d568c8757baff08` passes, with `RIDEGURU_SMOKE_ACCESS_CODE` and a synthetic rider password in the environment. It first checks that a page and the API refuse a caller without the gate.
   - Take the first backup with `backup.py` and run the restore drill into a scratch database.
9. **Record on #210:** the commit, the dataset id, the smoke output, the backup sha256 and the restore result. Testers use only the fixture accounts. There is no public link listing.

**Stop or roll back** whenever any step fails. See "Rollback" below. Removing the interlock variable stops the next start.

## Service layout

| Railway service | Source | Notes |
|---|---|---|
| `rideguru-protected-test` | This repository's `Dockerfile` and `railway.toml` (health check `/health`, one replica, no auto-restart) | Volume mounted at `/data`; the map lives at `/data/houston-map` |
| PostgreSQL 16 | Railway PostgreSQL | Private network only; no public TCP proxy |
| Redis 7 | Railway Redis | Private network only; password required |

Domain: one Railway-generated domain, created only after G1 and G2. There is no custom domain and no
public listing.

## Variables (names only; values are generated and entered by the owner)

| Variable | Value |
|---|---|
| `STAGING_DATA_PROFILE` | `postgres-core-test` |
| `STAGING_MODE`, `STAGING_HOST`, `STAGING_ACCESS_CODE` | Per G1 (`railway-edge`, the exact Railway domain, the owner-shared access code). `STAGING_PROXY_CIDR` must not be set |
| `STAGING_PG_SCHEMA` | `rg_test_preview_<name>` |
| `STAGING_PG_DSN` | A reference to the PostgreSQL service's private URL, with database and user `rideguru_test` |
| `STAGING_PG_NETWORK` | `railway-private` |
| `STAGING_PG_REDIS_HOST`, `STAGING_PG_REDIS_PORT`, `STAGING_PG_REDIS_PASSWORD` | From the Redis service: its `*.railway.internal` name, port, and password (24–128 characters). A Redis that answers without the password is refused |
| `STAGING_RELEASE_APPROVED`, `STAGING_RELEASE_COMMIT` | Set by the release steward: `reviewed-protected-preview` and the exact reviewed 40-hex commit, which must equal Railway's `RAILWAY_GIT_COMMIT_SHA` |
| `STAGING_PG_PICKUP_KEY` | 64 hex characters: `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `STAGING_PG_TEST_PASSWORDS` | JSON for `rider_one`, `rider_two`, `driver_one`, `driver_two`. Each is 24–128 characters and all are distinct |
| `STAGING_PG_STAFF_TEST_PASSWORDS` | Optional JSON for the five staff accounts; without it `/admin` stays off |
| `RIDEGURU_MAP_DATA_DIR` | `/data/houston-map` |

Never set `RIDEGURU_MODE`, `PRODUCTION_ENABLED`, `STAGING_PROXY_CIDR` or any `PG*` variable; startup
refuses them, and refuses a Railway environment whose name is missing or contains `prod`. Assistants
don't create these values.

## Map data on the volume

The map is not in the image and not in git. Install it once per volume from the published package
(see `docs/HOUSTON_MAP_DATA.md`):

```sh
# inside the app service (railway ssh), with the archive and manifest fetched from the owner's storage:
python3 -I /app/scripts/houston_map_package.py install --archive /data/incoming/rideguru-houston-map-20261224.tar.gz \
  --manifest /data/incoming/rideguru-houston-map-20261224.manifest.json \
  --dest /data/houston-map --expect-sha256 <published sha256>
```

The image carries the installer at `/app/scripts/houston_map_package.py` (#253), and the protected
runtime's packages (psycopg, redis, numpy) from `requirements-protected-runtime.txt`.

The installer checks the archive, every file and the dataset id before an atomic swap, and keeps the
old copy as `/data/houston-map.previous`. Any failure leaves the current map untouched. After an
install, restart the service: places load into PostgreSQL once per dataset id. Tiles warm up in the
background, about 70 s for Houston.

## Migrations

Startup applies `backend/pg_migrations/*.sql` in order. They are contiguous, and each is checked
against its recorded sha256, so an edited or missing migration refuses startup. Migrations are
forward-only: **take a backup before every deploy that adds a migration.**

## Health checks

- `/health` (Railway health check, any Host, no gate): 200 only when the schema marker, the exact
  migration set, the exact fixture accounts and a Redis PING all pass; otherwise 503. The result is
  cached for 2 seconds, so a flood of health requests cannot become database load. It never returns
  details.
- `smoke.py` (after each deploy) checks:
  - health
  - the three pages and their security headers: no-store, nosniff, frame deny, a CSP without
    wildcards or outside hosts, geolocation off except same-origin on `/driver`, and HSTS on HTTPS
  - behind the gate: a page and the API refused without it, a wrong code refused, then the gate with
    `RIDEGURU_SMOKE_ACCESS_CODE` (HttpOnly, Secure, SameSite=Strict cookie)
  - anonymous API refusal
  - the tile bounds and that no stray files are served
  - with `RIDEGURU_SMOKE_RIDER_PASSWORD` in the environment, a synthetic sign-in, the map dataset id,
    a tile, a place search, then sign-out

```sh
RIDEGURU_SMOKE_ACCESS_CODE=… RIDEGURU_SMOKE_RIDER_PASSWORD=… python3 -I deploy/railway-protected/smoke.py --base https://<domain> \
  --expect-dataset <dataset_id>
```

## Backups

`backup.py` passes the password to pg_dump through the child's environment, never on a command line.

```sh
SRC_DSN=… python3 -I deploy/railway-protected/backup.py backup --dsn-env SRC_DSN --schema rg_test_preview_<name> --out ./backups
# drill: restore into a fresh, empty database and compare every ledger table
DRILL_DSN=… python3 -I deploy/railway-protected/backup.py restore --dsn-env DRILL_DSN --dump <file> --manifest <file>
```

- Take a backup before every deploy and daily while the test environment exists. Keep the dumps off
  the platform.
- Railway's own PostgreSQL backups, where the plan has them, are an extra layer, not a replacement.
- The drill is automated in `tests/test_pg_redis_backup_drill.py`. It covers real completed, tipped
  and rated journeys, then restores and checks that every ledger table is identical. It also checks
  that a tampered dump and a restore over a live schema are refused.

## Rollback

1. **App:** redeploy the previous Railway deployment (the same image). Without a new migration,
   that's all.
2. **Schema:** if the deploy added a migration, restore the pre-deploy backup into a fresh PostgreSQL
   service, point `STAGING_PG_DSN` at it, then redeploy the previous image.
3. **Map:** `mv /data/houston-map /data/houston-map.bad && mv /data/houston-map.previous /data/houston-map`,
   then restart.
4. **Existing rides:** all rides are synthetic test rides. A restore returns them to the backup's state.

## What stays off

- Real payments: the capture and tips are synthetic test ledger entries.
- Public riders: fixture accounts only, with no sign-up.
- Production operations.
- Unrestricted agent tools.
- H3.
- Any paid map API: the map is self-hosted. The Google and Apple navigation links are optional and
  tap-only.
