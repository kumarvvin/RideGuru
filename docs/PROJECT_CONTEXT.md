# RideGuru project context and technical decisions

Read this file first in any new session (Claude, OpenAI or human). It records the
product intent, the decisions made in owner discussions, what is built, what is open,
and how to run and test it. It is a record of decisions, not an approval to deploy,
spend, or merge. The governance rules in [AGENTS.md](../AGENTS.md) and
[CO_DEVELOPMENT.md](CO_DEVELOPMENT.md) still apply and take precedence.

Last updated: 2026-12-21. Check GitHub for newer changes before relying on any
status line below.

## 1. Product intent

- A Houston ride app in the spirit of Namma Yatri, for US drivers: a driver-owned
  cooperative, **no commission**, a driver subscription instead, public books, open source.
- Airport transfers first (IAH, then HOU). Katy and West Houston are the first
  neighbourhood; Galveston is modelled.
- Drivers set their own fares. Riders see offers from verified, eligible drivers.
- Drivers can bring their own clients (some run businesses of 100 to 2,000
  passengers) and run them through the app so there is no reason to bypass it.
- Full original requirements: [AeroLoop Master Requirements v4.0](requirements/AEROLOOP_MASTER_REQUIREMENTS_V4.md).
  Short public version: [REQUIREMENTS.md](REQUIREMENTS.md). Newer explicit rules win.

## 2. Standing rules from the owner

- Synthetic data only. Never real names, addresses, phone numbers, payment details,
  credentials or API keys in code, tests, docs or commits.
- No deploying, no paid APIs, no AWS changes. Ask first.
- Assistants do not create accounts or keys. The owner creates them; code reads keys
  from environment variables.
- A human merges. An assistant never approves or merges its own PR.
- One branch per task (`claude/<topic>`); never commit to main. Do not edit
  `.github/`, `governance/`, `AGENTS.md`, `CLAUDE.md`, `LICENSE*` or `template.yaml`.
- New code files carry `SPDX-License-Identifier: AGPL-3.0-only` (`#` in Python,
  `//` in TS/JS, `<!-- -->` in HTML).
- Identity, payments and dispatch are Codex's lane (issue #54). Flag any cross-lane
  change in the PR.
- Never weaken a test or safety invariant to get CI green.
- The `proposal-scope` CI check fails on every PR because it needs `Proposal: #N` and a
  revision in the PR body. It is not required and not a code problem.

## 3. Architecture in one page

- **Backend:** Python 3.12, standard library only. `CommunityMarket` mixin class.
  Quick demo server on port 8081 (`community_local.py`, `X-Demo-Actor` header) and the
  signed-in `PilotMarket` on port 8082 (`pilot_local.py`).
- **Web:** `web/app.html`, one file, `h()` element builder. Spanish strings in
  `web/i18n/es.json`, embedded with `python3 scripts/embed_i18n.py`.
- **Phone app:** `mobile/` (Expo, React Native, TypeScript). API types come from
  `docs/api/app-openapi.json` via `npm run -s gen:api`.
- **API contract:** `scripts/build_app_openapi.py` writes `docs/api/app-openapi.json`.
  `tests/test_app_contract.py` requires that the web app uses every contract operation.
- **Storage:** `SQLiteMarket` in `backend/community_store.py`.
  - In-memory cache keyed by a `store_generation` counter.
  - `_save_changes` writes only changed entities. `RIDEGURU_STORE_VERIFY=1` runs a
    full comparison after each save (use it in tests).
  - Finished rides older than 48 hours move to the `ride_archive` table. Rides with an
    unpaid in-app fare, or an open case or refund, stay live. Opening an archived ride
    by ID restores its group.
  - History views read live plus archive.
  - `QUIET_FOR = timedelta(0)`: the quiet-read shortcut is off because it caused
    "Ride changed" at pickup. Do not turn it back on without re-running the journeys.
- **Production path (not started):** PostgreSQL (see POSTGRES_RESERVATION_FOUNDATION.md);
  needs an explicit AWS go-ahead from the owner.

### Capacity result (30,000 rides per month target)

Measured at 6 months of data (180,000 archived rides plus 3,500 live): rider trips
76 ms, booking 83 ms, public books 107 ms, admin overview 152 ms, cold start 0.7 s,
memory 310 MB, database 1.2 GB, about 6 requests per second with 8 users at once.
Scripts: `scripts/data_layer_benchmark.py`, `scripts/data_layer_scale.py`.

Still open:

- Batched driver invitations (about 10 drivers per round). Today every booking invites
  every available driver, which makes the invitation list slow (about 240 ms). This
  touches dispatch, so it needs Codex review.
- A single "anything new?" check from the apps. Open apps currently send about 48 to 60
  requests per minute.

## 4. Flight tracking

- Simulated airline `RG` with test flight numbers: the hundreds digit is hours to
  arrival; the last digit gives the case (0 to 4 on time, 5 +10 min, 6 +60 min,
  7 +150 min, 8 cancelled, 9 25 min early).
- Lookups are scheduled, not constant: from 3 hours before landing every 30 minutes,
  every 15 minutes in the last hour, stop at the gate or on cancellation.
  `next_check_at` is stored on the flight (`backend/flight_tracking.py`).
- Drivers currently see changes only while the app is open (5 second refresh). Planned:
  Expo push notifications (free) with a confirm, remind, hand-off sequence.
- A real flight data provider and its cost are undecided. Owner decision needed.

## 5. Maps, address search and routing

Decision record from the research and owner discussion.

- Namma Yatri uses Google Maps Platform (Navigation SDK and Routes API) plus OSM/OSRM.
  Uber open-sources H3, kepler.gl and deck.gl, not its maps.
- Problem found: address search used the public Photon service, which found the
  street but not the house number (for example a Katy street address that
  OpenStreetMap's own Nominatim does find). Nominatim finds house numbers, so it is
  the fallback.
- Pricing facts gathered (check again before spending, prices change):
  - Google: 10,000 free calls per month on most SKUs; Geocoding $5 per 1,000; Routes
    $5 per 1,000; Maps $7 per 1,000; Navigation SDK $25 per 1,000.
  - HERE: 30,000 free geocode and autocomplete requests per month, then $0.83 per 1,000.
  - TomTom: 2,500 free non-tile requests per day, blocks instead of billing.
  - Mapbox: permanent geocoding (needed to store pickup points) has no free tier.
  - Geoapify: 3,000 free credits per day with attribution; OpenStreetMap data.
  - OpenFreeMap: free vector tiles, no key. Photon and Nominatim are free but the
    public Nominatim server allows one call per second.
- Cost at 30,000 rides per month: Google only is roughly $425 to $455 per month (plus
  about $725 with in-app navigation). A cheaper mix is roughly $200 per month: a hosted
  geocoder for address search only, self-hosted OSRM (about $20 to $40 per month), and
  driver navigation handed off to Google, Apple or Waze.
- Built (maps PR from `claude/maps-routing`; check whether it has merged):
  - Our own server answers place search at `GET /geo/api/?q=` and `GET /geo/reverse?lat=&lon=`
    (`backend/geocoding.py`, served by both `community_local.py` and `pilot_local.py`).
    The web page (same origin, CSP `connect-src 'self'`) and the phone app
    (`Api.geo()` on the backend base URL) never call a vendor. Both calls are in the API
    contract (public, no sign-in), with a `GeoResults` schema.
  - Provider chain from `RIDEGURU_GEOCODERS` (default `photon,nominatim`; `tomtom` and
    `here` are skipped while their key is unset). Nominatim is asked only when the rider
    typed a house number that the providers before it missed. Results are cached for
    24 hours, but only when every provider asked answered. Each device is limited to
    30 searches a minute. Results are biased to Houston. If every provider asked fails,
    the answer is 502.
  - Road distance: `backend/road_routing.py` asks OSRM (`RIDEGURU_OSRM_URL`, or
    `AERO_PILOT_OSRM_PORT` locally) and falls back to the straight-line estimate when
    OSRM is unset, down or has no route. Quotes carry `distance_source` (`ROAD` or
    `STRAIGHT_LINE`), and the notice says which. Example of why it matters: a real road
    route is about 46 to 48 miles where the straight-line model said 41.
  - "Navigate with" for drivers: Google Maps, Apple Maps and Waze, plus Organic Maps
    and OsmAnd on Android only. It is remembered per driver on the device
    (`rg.nav.<driver>`); the default is Apple Maps on iPhone and Google Maps elsewhere.
    Web: `mapsLinks()` in `web/app.html`. Phone: `mobile/src/navigate.ts` and
    `NavigateWith` in `Drive.tsx`. The Organic Maps (`om://route`) and OsmAnd
    (`osmand.api://navigate`) links have not been tried on a real Android phone yet.
  - Tests: `tests/test_maps_geocoding.py` (fake providers and fake OSRM),
    `tests/test_navigate_with.py` (web and phone code run in node).
- #86 (scope approved on revision `cb6200c6…`): a street map on this device (MapLibre GL JS
  6.23.1, vendored and served same-origin, synthetic test streets, no outside requests), opt-in in
  Account; a pickup pin that can be dragged, moved with the arrow keys or buttons, re-quotes on every
  move and can be put back; the same pin buttons on the phone. Public tile hosts (OpenFreeMap, OSM
  default, Google) are still not approved. Details: `docs/STREET_MAP.md`.
- Still planned: a 50-address provider test at Katy addresses comparing Photon,
  Nominatim, Geoapify, TomTom, HERE and Google before choosing. It needs network access
  to the providers and the owner's keys.
- Environment variables (names only, never values in the repo):
  `RIDEGURU_GEOCODERS`, `RIDEGURU_PHOTON_URL`, `RIDEGURU_NOMINATIM_URL`,
  `RIDEGURU_TOMTOM_KEY`, `RIDEGURU_HERE_KEY`, `RIDEGURU_OSRM_URL`.
- Key handling for the owner: [MAPS_AND_KEYS.md](MAPS_AND_KEYS.md). It covers creating
  TomTom and HERE keys, restricting and rotating them, spending alerts, running OSRM
  with Texas data, and a provider terms table to fill in before turning a provider on.

## 6. Product decisions and open proposals

Screen review (web, against Uber and Namma Yatri) recommended five steps: maps first,
then a simpler booking screen (one button plus an Options sheet, clear pickup time,
plain wording, test controls hidden), driver profile, lighter driver screens, phone app
in line with the web.

Proposed, not yet approved by the owner:

- **Driver profile for riders:** today riders see only a placeholder plate and the
  driver's account ID. Proposal: car photo or scan of registration, selfie from
  verification as the profile photo, make, model, colour, plate, and a "this isn't my car"
  button before the pickup PIN.
- **Booking and receipt numbers:** booking numbers like `RG-7KQ4-M2XD` (8 random
  characters from an alphabet without look-alikes, with a leg suffix for round trips);
  receipts like `RCPT-2027-000142` (gapless, per year). Internal ride ID stays separate.
- **Driver verification:** scan a real driver license in the app, work authorization
  check for non-citizens. ID-check vendor and attorney policy are undecided.
- **Push notifications** for flight changes and offers.

## 7. Current status (verify on GitHub)

- Merged to main: PRs 76 to 80 (pay options, admin console, own rides, driver
  verification, and related).
- PR 83: brings flight tracking (81) and the data layer (82) into main. Check whether it
  is merged.
- PR 84: `mobile/.npmrc` with `legacy-peer-deps=true` so `npm install` works.
- Branch `claude/maps-routing`: maps and routing work in progress, not yet pushed.
- Known environment-only test error: `test_foundation` (needs `boto3`).

## 8. How to run and test

Local, synthetic only.

```bash
python3 community_local.py     # quick demo, http://127.0.0.1:8081/
python3 pilot_local.py         # signed-in pilot, port 8082
python3 -m unittest discover -s tests          # unit suite (test_foundation needs boto3)
RIDEGURU_STORE_VERIFY=1 python3 -m unittest discover -s tests
python3 scripts/build_app_openapi.py           # regenerate the API contract
python3 scripts/embed_i18n.py                  # embed Spanish strings after editing es.json
python3 scripts/community_smoke.py
python3 scripts/community_journey_smoke.py
python3 scripts/pilot_first_ride_smoke.py
python3 scripts/pilot_return_route_smoke.py
RIDEGURU_CHROMIUM_EXECUTABLE=/usr/bin/google-chrome python3 scripts/review_browser_smoke.py
RIDEGURU_CHROME=/usr/bin/google-chrome python3 scripts/app_e2e.py <journey>
```

Phone app: `cd mobile`, `npm ci --legacy-peer-deps`, `npm run -s gen:api`,
`EXPO_OFFLINE=1 CI=1 npx expo export --platform web --output-dir dist`. Browser
preview of the phone app: `python3 scripts/mobile_web.py` from the repo root (not from
`mobile/`). Node 22.13 or newer is needed.

Journeys in `scripts/app_e2e.py` include signed_in (about 8 minutes), demo_ride,
pay_options, flight_tracking, mobile_flight_tracking, own_rides, admin_console,
driver_verification, shared_rides, trip_link, withdraw_offer, live_tracking and
mobile_ride_back. `mobile_ride_back` has failed once near the top of the hour and passed
on rerun (clock sensitive).

Windows notes from the owner's machine: port 8090 can be blocked (use 8765); the browser's
"Use my current location" fails when Windows location is off (use Chrome DevTools
Sensors, or test on a phone with `--https`).

## 9. Working tips for assistants

- Start each session with: read this file, AGENTS.md, CO_DEVELOPMENT.md, then the active
  issue. Fetch the exact integration base; main may lag.
- Keep PRs small (one topic). Run targeted tests while working and the full suite once
  before opening the PR. Long end-to-end journeys are what make a PR slow.
- Open PRs through the REST API if GraphQL is blocked:
  `gh api repos/kumarvvin/RideGuru/pulls -f title=... -f head=... -f base=... -F body=@file`.
- Do not assume another assistant sees this chat. Put decisions here or in the issue.

## 10. Waiting on the owner

- Merge PR 83 and PR 84.
- Go-ahead on the driver profile (photo, car, plate) PR.
- Go-ahead on batched invitations and the single "anything new?" check (Codex review).
- Booking and receipt number format.
- Push notification approach.
- Address search provider choice after the 50-address test (needs free TomTom and HERE
  keys created by the owner).
- Real flight data provider and cost; ID-check vendor; attorney policy on work
  authorization.
- PostgreSQL and AWS step for production.

## 11. Everything the owner has asked for (running checklist)

This list comes from the owner's requests across sessions. "Evidence" names the code or
test that exists today; confirm in the repo before claiming a status. Detailed
requirement-by-requirement status lives in [FUNCTIONAL_COMPLETENESS.md](FUNCTIONAL_COMPLETENESS.md).

| Owner request | Evidence in repo (verify) | Still open |
|---|---|---|
| Usable app, UI and UX first, "similar to Uber", clean Dribbble-style look | web/app.html, mobile/ | Booking screen simplification, plain wording, test controls hidden, lighter driver screens (section 6) |
| Namma Yatri style: no commission, driver subscription, public books | README, `backend/subscriptions.py`, `backend/ledger.py` | Real accounting, bounty payouts |
| Cooperative governance, bounties, open source, Colorado-style co-op reference | governance/, CONTRIBUTION_WORKFLOW.md | Runtime voting and membership (register item 17) |
| Phone apps for iOS and Android | `mobile/` (Expo) | Store builds, push notifications, background updates |
| Web app and phone app stay in step | contract test `tests/test_app_contract.py` | Phone parity after each web change |
| Spanish interface | `web/i18n/es.json`, `tests/test_i18n.py` | Translate every new string |
| Shared rides | `backend/shared_rides.py`, journey `shared_rides` | Pooling policy |
| Empty-leg discounts and return trips | `backend/empty_legs.py`, `return_optimizer.py`, `RETURN_OPTIMIZATION.md` | Real road and traffic validation |
| Passenger and driver avatars, business and personal profiles | web and mobile profile screens | Driver photo, car and plate for riders (section 6) |
| Drivers bring their own clients and run their business in the app | `backend/driver_business.py`, `driver_economics.py`, journey `own_rides` | Public explanation of why not to bypass the app |
| Driver verification: scan a real license, work authorization for non-citizens | `backend/driver_verification.py`, journey `driver_verification` | Real ID-check vendor, attorney policy on work authorization |
| Pay options and a 5% payment fee question | `backend/payment_choice.py`, journey `pay_options` | Real payment provider (Codex lane) |
| Admin login and console | `backend/staff_console.py`, journey `admin_console` | MFA, audit retention |
| Flight tracking and delay notice to drivers | `backend/flight_tracking.py`, journeys `flight_tracking`, `mobile_flight_tracking` | Real flight data, push to drivers |
| Live tracking and trip share link | journeys `live_tracking`, `trip_link` | Real device GPS, ETA |
| Data layer that holds at 30,000 rides per month | `backend/community_store.py`, benchmark scripts | Section 3 open items, PostgreSQL |
| Exact house-number address search, maps, road distance | branch `claude/maps-routing` (in progress) | Section 5 |
| Booking numbers like an Amazon order ID, gapless receipts | Proposed only | Owner approval |
| Test each feature properly, not only the happy path | tests/, scripts/ journeys | Real-address test (50 Katy addresses) |
| Work with Codex/ChatGPT and other assistants through GitHub | AGENTS.md, CO_DEVELOPMENT.md | Add link to this file in AGENTS.md (human) |

## 12. For any new model or contributor

Models differ in speed and cost, so match the work to the model:

- **Faster models, medium effort:** UI changes, map and address fixes, tests, docs, translations.
- **Strongest models, high effort:** dispatch, payments, identity, the data layer and
  security review. Another contributor reviews these and a human merges.
- **Any model:** read sections 1, 2 and 9 first; keep PRs to one topic; leave a handoff
  note on the issue with the commit SHA, tests run, what is unresolved and what comes next.

Before closing a task, record any new decision in this file so the next contributor
does not need the chat that produced it. If this file and the code disagree, trust the
code and fix this file in the same PR.
