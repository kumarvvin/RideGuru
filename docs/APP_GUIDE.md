# Trying the RideGuru app (`/app`)

`/app` is the phone-first rider and driver app. The page at `/` is the operations console,
for reviewers and support. Everything is test data. Never enter real names, phone numbers,
addresses, documents or card details.

You need Python 3.12. From the repository folder:

```
python -m pip install -r requirements-dev.txt
```

## Quick demo: no accounts

```
python community_local.py
```

Open http://127.0.0.1:8081/app. Tap the name at the top right to switch between Rider A, Rider B,
Driver A and Driver B. The demo drivers are already approved and available.

A full ride:

1. **Rider A**: Book → choose **Airport** or **City ride**, the areas, the pickup and drop-off points
   and the time → **Request offers**. **Round trip** books both legs in one request. A city ride
   starts on **Now** (pickup in about 10 minutes, **Find a driver now**); choose **Schedule** to
   pick a time.
2. **Driver A**: Today → tap the suggested fare or a +10/+20/+30% step (or type another amount, up to
   30% above the suggestion) → **Send offer**.
3. **Rider A**: Trips → **Accept**.
4. **Driver A**: Rides → **Start driving to pickup** → **I've arrived**.
5. **Rider A**: Trips → **The car matches. Show my PIN**.
6. **Driver A**: type the PIN → **Start trip** (allowed from the pickup time) → **Complete trip**.

To finish a ride quickly, book a city ride **Now**.

### Fair fares and the driver subscription (test policy `rideguru-fair-fares-v1`)

- The app suggests a fare from the vehicle's rate card (sedan: $5 + $1.15 a mile + $0.35 a minute,
  $24 minimum, a small peak-hour rise, $2 a stop). Drivers may ask for less, or up to 30% more.
- There's no commission and no platform fee: the driver keeps the whole fare. The rider also pays
  pass-through costs shown line by line: trip insurance ($3.00, sandbox), any airport fee and card
  processing (2.9% + 30¢).
- Drivers pay a flat subscription instead: $1.50 a completed trip, at most $10 a Houston day, nothing
  on days without trips, and the first 30 days from the first completed trip are free. Earnings shows
  today, the last 30 days and recent days. Nothing is charged in test mode.

## Real test accounts: signed-in mode

```
python pilot_local.py --init-reviewer reviewer-one   # once; asks for a password
python pilot_local.py
```

Open http://127.0.0.1:8082/app.

- **Rider:** Create a test account → I'm a rider. Book (optionally a larger vehicle, child seats,
  wheelchair access with an XL or SUV, and up to two short stops under **Extras**), then accept an
  offer with the simulated test card (no money moves).
- **Driver:** Create a test account → I'm a driver. Choose a vehicle and submit test documents.
- **Reviewer:** open http://127.0.0.1:8082/ in another browser or a private window, sign in as
  `reviewer-one`, and approve the driver. The driver's app updates by itself. Then switch
  **You're available** on.

Use a separate browser or private window for each account. A sign-in lasts for that browser
tab.

After a completed ride, riders and drivers can rate each other privately, and open support
cases (including lost and found items) from **Help**.

Drivers heading to the airport can open **Find a ride back** on Rides. Choose where you're going
back to, the longest you'll wait, when you need to be home and your price. The app checks open
return requests and shows how each compares with driving back empty. In signed-in mode, drivers
can also keep watching until their home-by time; matches appear on Rides.

Riders can add a test flight (numbers like `TEST-1234`) to an upcoming ride. A reviewer records
test flight updates in the operations console. If the flight lands late, the rider is offered a
later pickup; if a departure is at risk, they're asked to confirm their pickup time. If a moved pickup
affects an assigned ride, the driver confirms the new time (or releases the ride) before pickup.

## What it can't do yet

- **Phones:** both servers only accept connections from the same computer. Testing on a phone
  needs a test server the owner chooses (see issue #50).
- **Maps:** the route is a sketch from the area coordinates, not a street map. Drivers tap
  through to Google Maps or Apple Maps for directions.
- **Messaging:** there is no in-app chat, and a driver can't withdraw an offer yet.

## Resetting test data

Stop the server, then delete `.rideguru/community.sqlite3` (demo) or `.rideguru/pilot.sqlite3`
(signed-in mode).


## Trip location in the signed-in local pilot

Open the same confirmed trip on the rider and driver screens in separate browser profiles. Tap **Share sample pickup point** on either screen. The other participant sees a green marker on the route sketch, its age and reported accuracy. Samples use the pickup area's center. The sketch is schematic and cannot guide street navigation.

Each tap shares one point for up to 30 seconds. **Stop sharing** clears it on the server. The other screen removes the point on its next refresh, normally within five seconds, or when its freshness timer expires. A serious safety report or driver restriction clears sharing. An assignment change requires fresh consent. Reviewers cannot read points.

Device testing requires the operator's existing GPS switch, browser permission and confirmation for each point. Use only with consenting testers while parked. The app never starts a background location watch. A single point replaces earlier sharing for that trip and account, including a longer test session in the console.

The pilot uses one server process. Location stays in memory and disappears on restart. Only the event, actor, trip and time enter the audit trail. This feature has no external location provider or production tracking infrastructure.

## Driver schedule and replacement

On **Today**, urgent replacement invitations appear first. Eligible return opportunities and pickups in the previous drop-off area follow. The labels compare areas in your itinerary with the invitation's coarse pickup window. They do not rely on GPS, imply current proximity or reserve a booking.

On **Rides**, open **Update drop-off estimate** while parked and enter the minutes remaining. The local model keeps the later of the planned and reported finish, adds travel to the next pickup and allows 20 minutes for turnaround. It rounds spare minutes down. For example, a planned 1 PM drop-off and 1:30 PM pickup in the same area leave ten minutes to spare. A 45-minute delay projects a 2:05 PM arrival.

When a future pickup no longer fits, the driver can confirm a replacement search. The server rechecks the ride version and timing in the write transaction. If the forecast improved, refresh the schedule. If recovery proceeds, the driver gives up that assignment and another eligible driver must accept the locked fare. Coverage is never guaranteed. A running ride stays with its driver. Unknown timing, pending changes and safety holds require review.

## Where the implementation runs

The signed-in pilot uses Python for booking, driver eligibility, scheduling, simulated settlement and recovery. SQLite stores local transactions. The browser app uses JavaScript and SVG. The Python return planner can call a separately running local OSRM service and optionally import H3 for area indexing. The schedule calculation above uses the local model. No Namma Yatri service or Uber ride API is required to run this flow.

## Checking the app end to end

`scripts/app_e2e.py` drives the app in a headless phone-sized browser against a fresh local server, the way a rider and a driver would:

- `demo_ride`: book, offer, accept, arrive, PIN, start, complete, earnings.
- `city_retry`: a city round trip whose first answer is lost, then a reload. Exactly two rides must exist.
- `ride_back_confirmation`: after a completed drop-off, a ride-back search needs a fresh "still at the airport".
- `signed_in`: XL, child seat, wheelchair and a food stop reach the driver; a flight delay moves the pickup only after the driver confirms.

```sh
python -m pip install playwright && python -m playwright install chromium
python scripts/app_e2e.py --list
python scripts/app_e2e.py            # about 10 minutes; trips wait for their real pickup time
```

Playwright is a developer tool only; the app and servers still need nothing beyond Python's standard library. The calls the app makes are pinned in [`docs/api/app-openapi.json`](api/README.md).
