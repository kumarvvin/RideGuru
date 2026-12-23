<!-- SPDX-License-Identifier: AGPL-3.0-only -->
# Maps, place search and API keys: owner guide

This guide is for the project owner. Assistants do not create accounts or keys, and
never put a key in the repository, an issue, a PR or a chat. The owner creates the
keys, and the server reads them from environment variables.

Last checked: 2026-12-21. Provider consoles, free tiers and prices change often.
Each section below says what to confirm on the provider's own site before relying on it.

## 1. What talks to whom

```
phone / web app ──► our server  GET /geo/api/?q=…   (place search)
                                GET /geo/reverse?lat=…&lon=…
                                POST /quotes  (road distance)
our server ──► Photon / Nominatim / TomTom / HERE   (backend/geocoding.py)
our server ──► OSRM route planner                    (backend/road_routing.py)
```

- The phone and the web page never call a map vendor. Keys stay on the server.
  The page's Content-Security-Policy is `connect-src 'self'`.
- Search results are cached for 24 hours, and only when every provider asked
  answered. Each device is limited to 30 searches a minute.
- Without a route planner, prices use the straight-line estimate. Quotes say which
  one was used: `distance_source` is `ROAD` or `STRAIGHT_LINE`.
- The street map on this device (#86, Account → Street map) loads MapLibre and its synthetic
  streets from our server too: `docs/STREET_MAP.md`.
- The driver's "Navigate with" button only opens the driver's own maps app
  (Google Maps, Apple Maps, Waze, Organic Maps or OsmAnd). It needs no key.

## 2. Environment variables (names only)

Set these in the server's environment or the host's secret store. Never put values
in a file inside the repository. `.env` and `.env.*` are git-ignored, but don't
rely on that.

| Variable | What it does | Default when unset |
|---|---|---|
| `RIDEGURU_GEOCODERS` | Provider order, comma separated: `photon`, `nominatim`, `tomtom`, `here` | `photon,nominatim` |
| `RIDEGURU_PHOTON_URL` | Your own Photon server | public komoot server (testing only) |
| `RIDEGURU_NOMINATIM_URL` | Your own Nominatim server | public OSM server (1 request a second, testing only) |
| `RIDEGURU_TOMTOM_KEY` | TomTom Search key (secret) | TomTom skipped |
| `RIDEGURU_HERE_KEY` | HERE Geocoding & Search key (secret) | HERE skipped |
| `RIDEGURU_OSRM_URL` | OSRM route planner, e.g. `http://127.0.0.1:5000` | straight-line prices |
| `AERO_PILOT_OSRM_PORT` | Local pilot only: OSRM on `127.0.0.1:<port>` | none |
| `RIDEGURU_LOCAL_MAP_STYLE` | #86: style URL of your own tile server on this machine, e.g. `http://127.0.0.1:8080/styles/basic/style.json` (loopback only) | synthetic test streets |

A keyed provider listed in `RIDEGURU_GEOCODERS` without its key is skipped silently.
Example order once a key exists: `RIDEGURU_GEOCODERS=tomtom,photon,nominatim`.
Nominatim is only asked when the rider typed a house number that the providers
before it didn't find.

## 3. Creating a TomTom key

1. Sign up at the TomTom developer portal (developer.tomtom.com) with the project's
   owner account, not a personal one if you can avoid it.
2. In the dashboard, open **Keys** (TomTom may call it "API keys" or put it under a
   project) and create a key named for its use, e.g. `rideguru-search-test`.
3. Enable only the **Search API** product on that key. RideGuru uses Search and
   Reverse Geocoding, which are part of Search. Leave everything else off.
4. Put the value in `RIDEGURU_TOMTOM_KEY` on the server. Add `tomtom` to
   `RIDEGURU_GEOCODERS`. Restart the server.
5. Test it with a public place, e.g. search for `Katy Mills` in the app.

**Spending:** as of the last check, TomTom's free tier gives a daily request
allowance and blocks requests over it until you add a payment method. Confirm
that in the portal. If you add a card, set the usage limit or alert the portal
offers before turning RideGuru on.

## 4. Creating a HERE key

1. Sign up on the HERE platform (platform.here.com). Choose the base or
   free-usage plan. HERE may ask for a payment card even for free usage.
2. Open **Access manager** → **Apps** → register a new app, e.g. `rideguru-search-test`.
3. In the app, create an **API key**. Use the API-key option, not OAuth
   credentials; RideGuru sends it as `apiKey`.
4. Put the value in `RIDEGURU_HERE_KEY` on the server. Add `here` to
   `RIDEGURU_GEOCODERS`. Restart the server.
5. Test it with a public place, as above.

**Spending:** as of the last check, HERE includes a monthly free allowance for
geocoding and autocomplete, then charges per 1,000 requests (see `PROJECT_CONTEXT.md`
section 5). Set a usage or budget alert in the billing pages, and a hard cap if one
is offered. Check usage weekly during the pilot.

## 5. Restricting keys

These keys are used **only by our server**, so:

- Give each key only the products it needs (Search only).
- Use a separate key per environment: local test, pilot and, later, production.
  A leak in one is then contained.
- If the console offers IP allow-listing for server keys, list the server's
  outbound IP. Domain or referrer restrictions are for browser keys, and these
  are not browser keys.
- Never ship a key in the phone app or the web page. The phone app is public:
  anyone can unpack it and read every string inside.
- The server sends the key to the provider in the request URL (`key=` for TomTom,
  `apiKey=` for HERE). Our server does not log `/geo/*` requests or the outgoing
  URLs. Keep it that way, and don't put a logging proxy between the server and
  the provider.

## 6. Rotating a key

Rotate on a schedule (e.g. every 90 days), and at once when someone with access
leaves or a key might have leaked.

1. Create a new key in the console. HERE lets an app hold two API keys at once.
   On TomTom, create a second key with the same products.
2. Put the new value in the server's secret store and restart the server.
3. Check that a search for a public place still works, and that the provider's
   usage page shows calls on the **new** key.
4. Delete or disable the old key.

If a key leaks (committed, pasted into an issue or chat, shown in a screenshot):
disable it **first**, then rotate, then check the provider's usage for calls you
didn't make. Deleting the commit isn't enough: assume anything pushed to GitHub
has been copied.

## 7. Never commit keys

- Keys live only in environment variables or the host's secret store.
- Before each commit: `git diff --cached | grep -iE "key=|apikey|secret|token"`
  should find nothing real. Tests use the placeholder `test-not-a-key`.
- GitHub secret scanning and push protection catch some provider keys. Turn them
  on in the repository settings if they're available. They don't catch all
  providers' keys.
- Don't paste keys into issues, PRs, chats with assistants, or screenshots.

## 8. Running OSRM with Texas data

OSRM is free software that plans car routes on OpenStreetMap roads. Run it on a
machine you control, and keep it reachable only from our server.

```bash
mkdir -p ~/osrm && cd ~/osrm
# Texas extract from Geofabrik (OpenStreetMap data, ODbL). Several hundred MB.
curl -LO https://download.geofabrik.de/north-america/us/texas-latest.osm.pbf

# Build the routing graph (car profile). Texas needs several GB of RAM for this step.
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend \
  osrm-extract -p /opt/car.lua /data/texas-latest.osm.pbf
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend osrm-partition /data/texas-latest.osrm
docker run --rm -t -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend osrm-customize /data/texas-latest.osrm

# Serve on the loopback interface only.
docker run -d --name osrm -p 127.0.0.1:5000:5000 -v "$PWD:/data" ghcr.io/project-osrm/osrm-backend \
  osrm-routed --algorithm mld /data/texas-latest.osrm
```

Then set `RIDEGURU_OSRM_URL=http://127.0.0.1:5000` and restart the RideGuru server.

Check it (Katy Mills to IAH, public places; OSRM takes **lon,lat**):

```bash
curl "http://127.0.0.1:5000/route/v1/driving/-95.8113,29.7714;-95.3414,29.9844?overview=false"
```

A quote between those places should now show `"distance_source": "ROAD"`. Road
distance is longer than the old straight-line estimate.

- Refresh the extract monthly: download it again and rerun the three build steps.
- Cost: a small cloud VM with enough RAM for Texas costs roughly $20 to $40 a month
  (see `PROJECT_CONTEXT.md` section 5). Don't create one without the owner's go-ahead.
- `router.project-osrm.org` (the public demo server) is fine for a few manual test
  lookups. Never use it for riders.
- Self-hosted Photon or Nominatim with Texas data works the same way. See each
  project's own install guide, and set `RIDEGURU_PHOTON_URL` or `RIDEGURU_NOMINATIM_URL`.

## 9. Provider terms: check before turning a provider on

RideGuru shows search results to riders, **stores** the chosen point and label
with each ride, caches answers for 24 hours, and will show them on a map that is
**not** the provider's own (OpenStreetMap tiles today; MapLibre and OpenFreeMap are
planned, see issue #86). Before adding a provider to `RIDEGURU_GEOCODERS`, read its
current terms and write the answers here:

| Question | Photon (public) | Nominatim (public) | TomTom | HERE | Google (not wired in) |
|---|---|---|---|---|---|
| May results be **stored** with a ride? For how long? | | | | | |
| May results be shown on **another provider's map**? | | | | | |
| Is a 24-hour **cache** allowed? | | | | | |
| What **attribution** must the app show? | | | | | |
| Request limits and **heavy-use** rules | | | | | |

What is already known (confirm on the sites):

- **OpenStreetMap data** (Photon, Nominatim, OSRM, OSM tiles) is under the ODbL.
  The app must show "© OpenStreetMap contributors". The public Nominatim server
  allows at most one request a second, needs a real User-Agent, and forbids
  search-as-you-type. RideGuru follows that by asking it only for house numbers.
  The public Photon and OSM tile servers are for light use. Self-host before real
  traffic.
- **Google Maps Platform** terms have historically required Geocoding results to be
  shown with a Google map and limited caching. That's why Google is only a
  "Navigate with" option here and not a search provider. Read the current terms
  before changing that.
- **TomTom and HERE** both have rules about storing results and about using them
  with other maps. Read them for the self-serve plan you signed up for. The rules
  can differ between plans.

## 10. Checklist before turning on a keyed provider

- [ ] Owner created the key (assistants never do).
- [ ] Key limited to Search only; separate key for this environment.
- [ ] Spending or usage alert set; hard cap if offered.
- [ ] Terms table in section 9 filled in for this provider. Storing, other maps and
      attribution are all allowed.
- [ ] Key set as an environment variable on the server only, and the server restarted.
- [ ] Test search for a public place works; usage shows on the new key.
- [ ] Rotation date noted in the owner's calendar.
