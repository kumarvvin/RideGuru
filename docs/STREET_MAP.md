<!-- SPDX-License-Identifier: AGPL-3.0-only -->
# Street map on this device and the pickup pin (#86)

Scope approved on proposal revision `cb6200c6c99935068d223344358a0a0aa82a89312394f6f4bd5b2b53fe1b2a0d`:
local or self-hosted MapLibre, the existing routing, a draggable and accessible pickup pin with re-quote,
and authorized trip location and ETA. **No public tile hosts, real location, paid APIs, keys or release.**

## What a rider sees

Account → **Street map** has three choices:

| Choice | What it does | Sends to other sites |
|---|---|---|
| Plain drawing (default) | The existing SVG drawing | nothing |
| Street map on this device | MapLibre with **synthetic test streets** from RideGuru's own server | nothing |
| OpenStreetMap pictures | The earlier opt-in, unchanged | the trip area, to OpenStreetMap |

The street map is used everywhere a trip map is shown: "Where to?", ride offers, the live trip with the
driver's car, and the driver's own view. When it can't run (no WebGL, the files are blocked, the GPU
context is lost, any map error before it is drawn), the plain drawing is shown in its place and the app keeps working.

Every map says what the line is: **Road route** when the server's route planner (OSRM) gave a road line,
or **Estimated path, not roads** otherwise. The plain drawing says the same. The attribution says
"Synthetic test streets, not real streets" and links the MapLibre licence.

## The pickup pin

On "Where to?" (riders only), the pickup can be fine-tuned:

- drag the pickup pin on the street map;
- or focus it (Tab) and use the arrow keys, about 30 m a press;
- or use the four **Move pickup pin** buttons, which also work with the plain drawing and on the phone.

Every move:

1. keeps the point exactly where the rider put it, labelled "Pin near …";
2. asks the server for the nearest address (`GET /geo/reverse`) for the label only;
3. re-quotes (`POST /quotes`). The server checks the service area: outside it, the quote is refused and
   there is **no Book button**. A pin that would only change the label does not re-quote, because the quote depends on the points.
4. shows "Pickup set by pin: … Check it's the right spot: the driver comes here."
5. offers **Put the pin back**, which restores the place the rider searched for.

Booking sends the pin's point and label (`origin`), like any other point. The note for the driver stays when the pin moves.

## How it is served (web)

| Path | File | Type |
|---|---|---|
| `/vendor/maplibre-gl/maplibre-gl.mjs` | MapLibre GL JS bundle | `text/javascript` |
| `/vendor/maplibre-gl/maplibre-gl-worker.mjs` | its worker, with its own policy `default-src 'none'; script-src 'self'; connect-src 'self'` | `text/javascript` |
| `/vendor/maplibre-gl/maplibre-gl.css` | its styles | `text/css` |
| `/vendor/maplibre-gl/LICENSE.txt` | BSD-3-Clause licence and notices | `text/plain` |
| `/map/streets.geojson` | synthetic streets (`scripts/build_synthetic_streets.py`) | `application/geo+json` |
| `/map/config.json` | which style is in use | `application/json` |

`backend/map_assets.py` serves only these exact paths, on the loopback Host checks the pages already use.

Page policy change: `script-src` and `style-src` gain `'self'` (the vendored files). Nothing else.
No `blob:`, no `worker-src`, no new hosts: the worker is a same-origin module worker, which `script-src 'self'` covers.
The style has no glyphs or sprites (no text layers, labels are page text), so there are no font or icon requests.
The journey `street_map` records every request and fails if any leaves the server.

### Your own tile server on this machine (optional)

For real streets without a third party, run your own tile server locally (for example a tile server
with an OpenStreetMap extract of Texas) and set `RIDEGURU_LOCAL_MAP_STYLE` to its style URL. Only
`http://127.0.0.1…` and `http://localhost…` are accepted. That origin is added to `connect-src` and
`img-src`, and to the worker's `connect-src`. Check the data's licence and attribution before using it.
Public tile hosts need a separate owner and privacy decision.

## Phone (Expo)

`@maplibre/maplibre-react-native` is a native module: it does not run in Expo Go and would need a
custom development build, which this phase doesn't approve. The phone keeps its existing map and gets
the same **Move pickup pin** buttons, re-quote, "Pin near …" label and **Put the pin back**.

**Capacitor (future):** the web app's map is plain web code (ES module, module worker, WebGL), so it is
expected to work inside a Capacitor WebView. That has **not** been tried on a real device yet.

Fixed on the way: the phone's "Where to?" crashed as soon as a pickup was chosen ("Cannot access … before
initialization", from the #91 note code reading saved places before they were declared). That's why
`mobile_where_to` failed on main.

## Upstream record

`web/vendor/maplibre-gl/VENDORED.json`: maplibre-gl **6.23.1**, BSD-3-Clause, from
`https://registry.npmjs.org/maplibre-gl/-/maplibre-gl-6.23.1.tgz`, with the tarball's SHA-256, npm
integrity and each file's SHA-256 (checked by `tests/test_street_map.py`). Files are copied unchanged
from `package/dist` and `package/LICENSE.txt`. Only the main bundle, the worker, the CSS and the licence are used.

## Rollback

Choose "Plain drawing" (the default): nothing from MapLibre is loaded. To remove it entirely, delete
`web/vendor/maplibre-gl`, `web/map` and `backend/map_assets.py`, and revert `sketch()` in `web/app.html`
to `sketchSvg()`. The pin buttons don't depend on MapLibre.

## Tests

- `tests/test_street_map.py`: vendored files match their record; streets are synthetic, inside the
  service area box and up to date; page policy adds only `'self'`; only a loopback tile server can be
  configured; unknown paths aren't served; both servers serve the files with the right types and
  headers; another Host gets nothing; phone crash regression and pin code.
- `scripts/app_e2e.py street_map`: MapLibre draws; drag, arrow keys and buttons move the pin with a
  re-quote; put back; outside the service area is refused with no Book button; booking keeps the pin;
  no request leaves the server; road route labelled; no WebGL and blocked files fall back; the phone pin.
- `RIDEGURU_E2E_MAP=local python3 scripts/app_e2e.py live_tracking`: the live trip with the car on the street map.

## Not yet

- Real streets by default (needs the owner's decision on a tile host, or a self-hosted tile server).
- A native map on the phone (needs a development build).
- Real-device evidence (Capacitor, iOS Safari, Android).

## Exported phone app on desktop (follow-up)

The Expo **web export**, when served by `scripts/mobile_web.py`, can now explicitly choose **Show street map on this device** on the Book home screen or Account → Street map → Local map. It uses the exact same vendored MapLibre and synthetic street source (or a configured loopback tile style), through the existing local backend relay. No provider key or new dependency. The home preview starts at the labelled Katy test area, not a guessed device location; a selected pickup replaces that center. Booking passes validated road geometry from a ROAD quote to the renderer, otherwise labels the estimated path; authorized driver/passenger points remain assignment-scoped. Native Expo Go still uses its existing fallback, and the non-drag pin controls remain available on web and native. Drawing is the default; the legacy public OSM pictures are still a separate explicit preference. The renderer only permits the relay origin and the configured loopback tile origin; missing map assets or WebGL fall back to the drawing. The relay preserves the worker's Content-Security-Policy and resource headers.

For synthetic desktop testing, `python -m unittest discover -s tests -p test_mobile_local_map.py` covers the module/relay and an optional actual browser harness. `python scripts/app_e2e.py street_map` must draw the exported phone home map, quote map, preserve the pin/re-quote journey and make zero external map requests. This does not provide real GPS, nearby pre-assignment cars, live traffic, real streets without a local tile server, or production readiness.

