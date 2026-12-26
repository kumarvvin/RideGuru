# Protected Railway test deployment kit (#250): preparation only

**Nothing here has been deployed or provisioned.** This kit describes and tests how a *protected
test* copy of the PostgreSQL + Redis runtime would run on Railway. It runs synthetic accounts only. It
has no public sign-up, no real payments and no production operations, and the #177 production hard
stop is unchanged. Deploying needs every gate below.

## Gates (all required before any deployment)

| Gate | What | State |
|---|---|---|
| G1 | **Runtime boundary change, security-reviewed.** Today the protected profile (`STAGING_DATA_PROFILE=postgres-core-test`) accepts only loopback PostgreSQL and Redis, and only `local` or `container-local` mode. It explicitly refuses `STAGING_PROXY_CIDR` and `STAGING_RELEASE_APPROVED`, and `staging.py` refuses the PostgreSQL runtime in `https-proxy` mode. Railway needs PostgreSQL and Redis on its private network and TLS at its edge. The change must allow exactly: `https-proxy` for this profile behind the existing host/CIDR/proto checks; PostgreSQL and Redis hosts limited to `*.railway.internal` (and loopback); and the release interlock. This kit does **not** make that change | Not started; needs its own proposal |
| G2 | Owner authorization of paid resources (two databases, a volume, the app) and of the deployment itself | Not given |
| G3 | The maintainer CI change on #210 (browser journeys mandatory) | Prepared; awaiting a maintainer |
| G4 | Independent review and merge of the V1 queue (#241 → … → #249) | In review |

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
| `STAGING_MODE`, `STAGING_HOST`, `STAGING_PROXY_CIDR` | Per G1 (`https-proxy`, the exact Railway domain, the verified ingress network) |
| `STAGING_PG_SCHEMA` | `rg_test_preview_<name>` |
| `STAGING_PG_DSN` | A reference to the PostgreSQL service's private URL, with database and user `rideguru_test` |
| `STAGING_PG_REDIS_PORT`, `STAGING_PG_REDIS_PASSWORD` | From the Redis service (the password is 24–128 characters) |
| `STAGING_PG_PICKUP_KEY` | 64 hex characters: `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `STAGING_PG_TEST_PASSWORDS` | JSON for `rider_one`, `rider_two`, `driver_one`, `driver_two`. Each is 24–128 characters and all are distinct |
| `STAGING_PG_STAFF_TEST_PASSWORDS` | Optional JSON for the five staff accounts; without it `/admin` stays off |
| `RIDEGURU_MAP_DATA_DIR` | `/data/houston-map` |

Never set `RIDEGURU_MODE` or any `PG*` variable; startup refuses them. Assistants don't create these
values.

## Map data on the volume

The map is not in the image and not in git. Install it once per volume from the published package
(see `docs/HOUSTON_MAP_DATA.md`):

```sh
# inside the app service (railway ssh), with the archive and manifest fetched from the owner's storage:
python3 -I - install --archive /data/incoming/rideguru-houston-map-20261224.tar.gz \
  --manifest /data/incoming/rideguru-houston-map-20261224.manifest.json \
  --dest /data/houston-map --expect-sha256 <published sha256> < scripts/houston_map_package.py
```

The `-` reads the tool from standard input, because the current image copies only `backend/` and
`web/`. G1's change should also copy `scripts/houston_map_package.py` into the image.

The installer checks the archive, every file and the dataset id before an atomic swap, and keeps the
old copy as `/data/houston-map.previous`. Any failure leaves the current map untouched. After an
install, restart the service: places load into PostgreSQL once per dataset id. Tiles warm up in the
background, about 70 s for Houston.

## Migrations

Startup applies `backend/pg_migrations/*.sql` in order. They are contiguous, and each is checked
against its recorded sha256, so an edited or missing migration refuses startup. Migrations are
forward-only: **take a backup before every deploy that adds a migration.**

## Health checks

- `/health` (Railway health check): 200 only when the schema marker, the migrations and the exact
  fixture accounts are present; otherwise 503. It never returns database details.
- `smoke.py` (after each deploy) checks:
  - health
  - the three pages and their security headers: no-store, nosniff, frame deny, a CSP without
    wildcards or outside hosts, geolocation off except same-origin on `/driver`, and HSTS on HTTPS
  - anonymous API refusal
  - the tile bounds and that no stray files are served
  - with `RIDEGURU_SMOKE_RIDER_PASSWORD` in the environment, a synthetic sign-in, the map dataset id,
    a tile, a place search, then sign-out

```sh
RIDEGURU_SMOKE_RIDER_PASSWORD=… python3 -I deploy/railway-protected/smoke.py --base https://<domain> \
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
