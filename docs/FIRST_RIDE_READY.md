# First ride test — authenticated local pilot (v0.12.1 draft)

**Synthetic only. No actual riders, driver identities, credit cards, commercial
bookings, or payments. No public access.** This is a functional test slice, not
a transportation service or production application.

## Start locally (Windows PowerShell, Linux or macOS)

Install Python 3.12 and Git. No cloud account, paid API or pip packages required.

```powershell
git clone --branch feature/12-1-review-hardening --single-branch https://github.com/kumarvvin/RideGuru.git RideGuru-v12-1
cd RideGuru-v12-1
python pilot_local.py --init-reviewer test-reviewer
python pilot_local.py
```

Choose an invented test password (12 or more characters) when prompted. Create
the reviewer only once; on subsequent runs omit the initialization command.
Open http://127.0.0.1:8082/ in three independent tabs/windows. Sessions are
kept in each page's memory; signing into another tab does not switch roles.
The app uses .rideguru/pilot.sqlite3. The separate demo remains
`python community_local.py` at port 8081, with its own database.
Do not tunnel or expose either server on the internet or LAN.

## Complete a first synthetic airport ride

1. Register an invented passenger handle (e.g. rider-test) and another
   invented driver handle (driver-test); log in to their respective tabs.
2. Driver: submit **VALID_TEST_DOCUMENTS** fixture. Reviewer: log in using the
   CLI-created account and approve the synthetic application. Driver: refresh,
   opt into availability, set an end time at least two hours ahead.
3. Passenger: request a Katy to IAH SEDAN ride for 3–5 minutes ahead.
   Driver: refresh invitations, submit a private $75.00 test bid.
4. Passenger: refresh offers; try DECLINE_TEST then APPROVE_TEST on checkout.
   A decline leaves the request open; approval locks the quote and driver.
5. Check Route estimate. The default is a modeled corridor, not GPS navigation.
   Driver: enable test location sharing and send a synthetic point. Passenger:
   refresh the assigned ride and location to see the fresh point. Both can
   revoke sharing. Passenger and driver should use refresh after changes.
6. Driver: select En route, then Arrived. Passenger: compare synthetic identity
   details, affirm match and generate the pickup PIN. Never issue it if the
   identity is suspected incorrect. Once the scheduled pickup is due, driver
   enters the PIN and starts the test ride, then completes it.
7. Passenger: view test payment and receipt. Driver: view simulated earnings.
   Reviewer: in the finance desk, select simulated payout. Reopen the app or
   restart it and sign back in to verify durable history and settlement.
8. Try a separate completed ride's refund **before** paying the driver, a
   driver release before pickup, passenger cancellation, and a delayed flight
   using the simulated interfaces. Pending refund review holds the payout.
   Real cancellation fees are not active; near-pickup fees require policy review.

## Optional routing/location experiments

The location buffer supports synthetic test points, 30-second freshness,
30-minute opt-in and explicit revocation. To exercise a browser's GPS locally
with your own explicit permission only, set AERO_PILOT_DEVICE_GPS=1 before
launch and select Start local device GPS test after refreshing location.
Do not use actual traveler/driver locations or real bookings. Device permission
and hardware behavior are unverified; no cross-device operation or background
mobile support. Exact coordinates are not persisted by the pilot.

AERO_PILOT_OSRM_PORT can point to a **separately installed/running local** OSRM
server (using a legally sourced road extract with Houston coverage). No OSRM
installation or map dataset is bundled. Preview uses only illustrative zone
centres, not addresses or airport terminal curb points. If the local service
is unavailable the labeled estimate falls back to modeled distance/time.
This does not yet drive pricing/dispatch or provide turn-by-turn navigation.
The driver return planner also uses an optional cached OSRM table of the same
centres; see [route-aware return guide](COMMUNITY_RELEASE_V0.11.md).

## Automated evidence

```powershell
python -m unittest discover -s tests -p "test_community*.py" -v
python scripts/community_smoke.py
python scripts/community_journey_smoke.py
python scripts/pilot_first_ride_smoke.py
```

The last script uses actual loopback HTTP and temporary SQLite with a
restart before PIN verification and after settlement. No real money.

## Reset / rollback

Stop the server; move the synthetic pilot database and its -wal/-shm
companions if present into a separate backup folder. Restart/reinitialize
with a new DB. v0.10 upgrades old *demo* schema 1/2 to schema 3; old versions
may reject schema 3. Back up demo state before opening it with this release.
Never swap demo and pilot DBs, and never use these files for real records.

## Gates before a real first ride

Complete remaining requirements and independent review. Verified driver
identity, vehicle and insurance evidence; passenger authentication, recovery
and anti-abuse; exact address/terminal and actual routing, live flight feed,
production mobile location/ETA, secure HTTPS two-device staging, sandbox
payment provider with webhook reconciliation and validated invoices, real
notification and staffed safety/fallback drills, performance/recovery tests,
insurance, Texas and airport permissions, operator accountability and cost
policy remain required. No cloud spend or deployment authorized.

For v0.12 repeat rides, preferences, test vehicle/equipment and stops, see [release walkthrough](COMMUNITY_RELEASE_V0.12.md). Use a separate synthetic database per version.
