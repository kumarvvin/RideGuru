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
   and the time → **Request offers**. **Round trip** books both legs in one request.
2. **Driver A**: Today → type a price → **Send offer**.
3. **Rider A**: Trips → **Accept**.
4. **Driver A**: Rides → **Start driving to pickup** → **I've arrived**.
5. **Rider A**: Trips → **The car matches. Show my PIN**.
6. **Driver A**: type the PIN → **Start trip** (allowed from the pickup time) → **Complete trip**.

To finish a ride quickly, book a pickup a few minutes from now.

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
