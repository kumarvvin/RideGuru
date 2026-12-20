<!-- SPDX-License-Identifier: AGPL-3.0-only -->
# RideGuru phone app (React Native + Expo)

The rider and driver app for phones. It uses the same API as the web app at
`/app`, pinned in [`docs/api/app-openapi.json`](../docs/api/README.md), so the
backend can be rebuilt without breaking it. Synthetic test data only.

## What works

| Rider | Driver |
|---|---|
| Book airport or city rides, one way or round trip (one request) | Sign up with test documents (signed-in mode) |
| Larger cars, child seats, wheelchair access, stops (signed-in mode) | Go online / offline |
| Compare private offers, accept (demo) or accept and pay (test card) | See invitations with the rider's needs; send a price; see your offer after a reload |
| Ask drivers again when nobody has offered yet | Take a replacement ride at the agreed price |
| Live ride: driver on the way / arrived, car and plate, 6-digit PIN | Confirm a changed pickup, on the way, arrived, start with PIN, complete |
| Link a test flight; move or keep the pickup when it's late (signed-in) | Find a paid ride back from an airport drop-off and offer on it |
| Get help: call 911, private safety report, support case (signed-in) | Get help on any ride |
| Past rides; private rating (signed-in) | Earnings; rate the rider (signed-in) |

Still only in the web app (`/app`): the always-on ride-back watch and trip
location sharing.

## Run it

You need Node 22+ and the RideGuru Python server.

```sh
# 1. Backend (from the repo root)
python community_local.py            # quick demo, port 8081
# or: python pilot_local.py --init-reviewer && python pilot_local.py   # test accounts, port 8082

# 2. App
cd mobile
npm install                          # mobile/.npmrc accepts a dev-tool peer warning (TypeScript 6)
```

**In a browser (fastest):**

```sh
npm run export:web                   # builds mobile/dist
cd .. && python scripts/mobile_web.py --backend http://127.0.0.1:8081 --port 8090
# open http://127.0.0.1:8090 and use a phone-sized window
```

**On your phone with Expo Go:**

```sh
python scripts/mobile_web.py --backend http://127.0.0.1:8081 --port 8090 --lan   # from the repo root
cd mobile && npx expo start                                                         # scan the QR code with Expo Go
```

In the app, open **Account** and set the server to `http://<your computer's
IP>:8090`. The relay only accepts phones when you pass `--lan`; use a trusted
Wi-Fi network and stop it when you're done. The backend itself keeps
listening on 127.0.0.1 only.

## Develop

```sh
npm run typecheck                    # TypeScript
npm run gen:api                      # regenerate src/api/schema.d.ts after the contract changes
python ../scripts/export_app_data.py # refresh places, routes and capacity from web/app.html
python ../scripts/app_e2e.py mobile_booking mobile_demo_ride mobile_demo_safety mobile_signed_in mobile_ride_back   # after export:web
```

- `src/api/client.ts`: typed client. Writes carry a retry key (`request_id`)
  that is reused until the server answers, so a lost response can't book or
  act twice.
- `src/screens/`: Book, Trips (rider); Today, Rides, Earnings (driver); Account; Help (help, ratings, flights); Return (ride back).
- `src/ui.tsx`: buttons, choices, steppers; colours match the web app.
- Use `npx expo install <package>` for new native packages so versions match
  the Expo SDK.

`tests/test_mobile_app.py` checks the generated files are current and that
every API path the app calls is in the contract.
