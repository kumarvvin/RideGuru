# Trying the RideGuru app (`/app`)

`/app` is the phone-first rider and driver app. The page at `/` is the operations console,
for reviewers and support. Everything is test data. Never enter real names, phone numbers,
addresses, documents or card details.

You need Python 3.12. From the repository folder:

```
python -m pip install -r requirements-dev.txt
```

On Windows, if the server stops with `No time zone found with key America/Chicago`,
run `python -m pip install tzdata` (Windows has no built-in time zone database).

## Language

Both apps speak English and Spanish. Choose **Language → Español** in Account (in the quick demo,
tap the name at the top right). Phones and browsers set to Spanish start in Spanish.

To change or add Spanish text, edit `web/i18n/es.json` (English text → Spanish, plus patterns for
text with times, prices or names in it), then run `python scripts/embed_i18n.py` to copy it into
`web/app.html` and the phone app. `tests/test_i18n.py` checks the copies, and the `spanish` journey
in `scripts/app_e2e.py` books a ride in Spanish in both apps. Text without a translation shows in
English.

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
   30% above the suggestion) → **Send offer**. Until the rider accepts, **Withdraw offer** takes it
   back, and a new offer can follow while the invitation is open.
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

**Sign in with a phone code (sandbox):** enter a test number (any area code with 555-0100 to
555-0199, for example `(713) 555-0142`) → **Text me a code**. No text message is sent: the app shows
the 6-digit code. A new number creates an account (choose rider or driver); the same number signs
back in to it later. Codes last 5 minutes and allow 5 tries; each number can ask for 5 codes per
15 minutes. Only a digest of the number is stored. Usernames and passwords still work (**Username**).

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
- **Maps:** the route line is modeled from area centers, not road geometry, and the arrival
  estimate isn't live traffic. Drivers tap through to Google Maps or Apple Maps for directions.
  Live location works in signed-in mode only, while the app is open (no background tracking).
- **Calls:** test calls show a masked number but don't ring anyone; real calls need a telephony
  provider the owner chooses.

## Resetting test data

Stop the server, then delete `.rideguru/community.sqlite3` (demo) or `.rideguru/pilot.sqlite3`
(signed-in mode).


## Empty miles, net and earnings rate (drivers)

- Each invitation shows the **empty drive to the pickup**: from the drop-off area of the driver's
  previous booked ride (straight line between area centers × 1.3). With no earlier ride the start
  point is unknown, since the app doesn't use GPS for this, so it says so.
- **Estimated net at the suggested fare** subtracts car costs for the trip and empty miles at the
  driver's own **Car cost per mile** (Earnings; 30¢ until changed, stored on the device).
- Earnings shows **per hour of trip time** over the last 30 days. Waiting and empty driving aren't
  counted yet, so the real hourly rate is lower; the screen says so.

## Where to? Book from any address or your current location

The **Book** tab opens on **Where to?** in both the web app and the phone app, like other ride apps:
a big **Where to?** button with **Now / Later**, your pickup ("use my current location"), four ways to
ride (**Ride**, **Airport**, **Reserve**, **Share & save**), and **Places**: the airports (with any flash
discount from a driver heading home empty) and your recent places. Tapping one opens the search or
goes straight to choosing a car; choosing a ride shows the map, the cars with their prices, and one
button at the bottom.


1. **Pickup:** tap **Use my current location**, or type an address or place. Phone browsers share
   their location only with secure (https) pages; on a phone, start the relay with `--https`
   (see `scripts/mobile_web.py`), or type the pickup.
2. **Where to?:** type any address or place. Airports and your recent places come first and work
   offline; other results come from Photon (OpenStreetMap data, free, no key; fair use).
3. **The map** shows pickup and drop-off, the distance and minutes. Distance is the straight line
   plus 25% (an estimate before booking, not road routing).
4. **Each car type** shows two prices: **Book now** (the public rate-card fare, fixed; the first
   driver to accept gets the ride) and **Offers up to** (the most a driver may ask if you choose
   **Get offers**). Book now is in the quick demo only until per-rider payment holds exist.
5. Drivers see only the area until the ride is theirs. The assigned driver sees the exact pickup and
   drop-off, and Google/Apple Maps open at that point. A driver's past trips keep the areas, not your
   address. Your own rides (and recent places) stay in your history.

Points are matched to RideGuru's areas: within 3 miles of IAH or 2 miles of Hobby counts as the
airport; anything else goes to the nearest area within 20 miles, so shared rides, flash discounts
and invitations keep working. **Pick a test place instead** opens the earlier form.

This is the first feature that stores real places. Before anyone other than you tests it, RideGuru
needs a written rule on who can see addresses and how long they're kept.

## Flight tracking for airport pickups (quick demo)

Booking a pickup at IAH or HOU asks for **Your flight**: airline, number, today or tomorrow,
and domestic or international (customs adds walking time). **Look up flight** shows the
scheduled and expected arrival and the terminal, and sets the pickup to the gate arrival plus
walking time (20 minutes domestic, 60 international). Riders already at the airport choose
**I've already landed**.

Test mode has no real flight data. Test flights use airline **RG**: the hundreds digit is the
hours until arrival (RG 306 arrives in about 3 hours) and the last digit is what happens:

| Last digit | Flight |
| --- | --- |
| 0–4 | On time |
| 5 | A few minutes late (no change) |
| 6 | An hour late |
| 7 | Two and a half hours late |
| 8 | Cancelled |
| 9 | 25 minutes early |

Delays show up about 4 hours before arrival. A flight 15 or more minutes late moves the pickup,
the rider sees why, and the driver confirms the new time. If the move clashes with the driver's
next ride, the driver is told to release one. Early flights never move the pickup earlier. A
cancelled flight puts the ride on hold (no no-show, free cancellation) until the rider gives the
new flight. Calendars and invitations show the flight and its status.

## Driver verification (quick demo)

Pick **New driver (not verified)** in the demo identities. Until verified, Today shows only
**Get verified to drive**:

1. **Scan your driver's license.** In a real build this is the app's own camera: the front, a
   short tilt for the hologram, the barcode on the back and a selfie. There is no photo upload.
   In test mode, pick a **test scenario** (everything matches, barcode doesn't match, state
   records don't match, selfie doesn't match, background record, blurry scan) and the end date.
2. **Citizenship or work permit.** A driver's license doesn't prove citizenship, so:
   - **U.S. citizen:** scan a U.S. passport or passport card.
   - **Permanent resident:** scan the green card. It isn't checked again when the card expires.
   - **Work permit:** scan the EAD with its end date. A person always checks it, reminders come 60,
     30 and 7 days before the end date, and on the end date the driver is paused. A renewal
     receipt can extend it once a person checks it.
3. **Clean checks are approved automatically.** Anything else goes to the **Membership** team in
   the admin console (**Driver checks**). A background record needs **Send notice** first; the
   driver can respond in the app, and **Don't approve** is refused until 5 business days have
   passed.

An expired license or work permit pauses the driver: they can't go online, and booked rides go
back out to other drivers. Scanning a current document brings them back. Driver A (U.S. citizen)
and Driver B (permanent resident) start verified with SAMPLE documents. No real document is read
anywhere; signed-in mode still uses the onboarding review.

## Driver businesses: your own customers (quick demo)

A driver with regular clients runs them through RideGuru:

1. **Driver → Calendar → Turn on My business.** Name the business and set the booking rules:
   how far ahead customers can book (up to 7 days), shortest notice, buffer after each ride, most
   rides a day, working days and hours, and whether co-op rides may fill the gaps
   (**Fill my gaps**) or not (**Own rides only**). The calendar shows the business code, like
   `RG-BC328C`.
2. **Rider → Account → My drivers.** Type the code and tap **Add** (on the phone: Trips → My
   drivers).
3. **Rider books that driver.** On the booking screen pick the driver under **Driver**, then
   **Then any driver** (the driver gets 10 minutes first) or **Only this driver**.
4. **The driver enters a ride for a customer who called.** Calendar → **Add a ride for a
   customer**. The rider sees "… booked a ride for you" in Trips and taps **Confirm**; the ride is
   booked with the driver at the driver's price.
5. **Calendar:** Day, Week and List views of the next 7 days, with the drive between rides,
   requests waiting for the driver, rides waiting for the rider and blocked time. **Block time**
   keeps customers out of a slot. **Customers** keeps a private note for each customer.

Signed-in mode doesn't have driver businesses yet.

## Admin console for the co-op team

Open **http://127.0.0.1:8081/admin**. In the quick demo, pick a team member at the bottom left;
in signed-in mode (port 8082) sign in with a reviewer test account (those are operations leads).

| Role | For | Can |
| --- | --- | --- |
| Operations lead | Setting up the co-op | Everything, including the older console at `/` |
| Co-op admin | Who is on the team | Read everything, change team roles, read the audit log |
| Support agent | Answering riders and drivers | Look up rides, people, payments and safety reports |
| Safety reviewer | Safety reports | Read and close safety reports |
| Dispatch and operations | Keeping rides moving | Run dispatch, review low offers, replace drivers |
| Treasurer | Money | In-app payments, card fees, what drivers owe the co-op |
| Auditor | Elected by members | Read everything, including the audit log; change nothing |

Sections: **Overview** (rides by status, drivers online, open safety reports, money, and a "needs
attention" list), **Rides** (search and filter; open a ride for its timeline and payment),
**Safety**, **Dispatch**, **Riders and drivers**, **Money**, **Team and roles** and **Audit log**.
Each role sees only its sections, and the server refuses anything the role isn't given. An admin
changes someone's role with a reason; nobody can change their own role. Every team action goes
in the audit log with who, what, before, after and why. The model follows Namma Yatri's provider
dashboard: roles bundle permissions and every screen asks for one.

## Paying the driver directly or in the app (quick demo)

Some drivers can't take card payments. Each driver chooses on **Today → How you get paid**:

- **Bookings only**: the app only books the ride. The rider pays the driver directly, when they
  get in or when they get out, with cash or the driver's own app (Zelle, Venmo, Cash App or other;
  the driver ticks which). The driver keeps the whole fare. The trip insurance and any airport fee
  are owed to the co-op and added to the driver's next subscription bill.
- **With payment**: the driver taps **Request payment** during or after the trip and the rider
  pays in the app. The app keeps **5%** of what the rider pays to cover card costs; the driver
  gets the rest.
- **Either** (the default): the rider's choice decides.

Riders choose too, under **How you'll pay** when booking: **In the app**, **Pay the driver** or
**Either**. The price is the same either way. A driver who only takes the other way isn't invited
to the ride. Each offer shows how the ride is paid ("Pay the driver directly: Cash, Zelle").

During the trip a direct-pay driver taps **Paid at pickup** or **Paid at drop-off** with the way
the rider paid, and the rider sees "Your driver confirmed payment". Finished rides still waiting on
payment show under **Earnings → Payment to collect**, and riders can pay a requested ride from
**Trips**. **Earnings → How you were paid** splits in-app and direct rides, the card fees and what
is owed to the co-op. Signed-in mode always pays in the app with the synthetic test card. No real
money moves in either mode.

## Flash discounts on empty trips home (drivers)

After a drop-off at the airport a driver usually drives home empty. On **Rides**, within 30 minutes
of finishing a trip to the airport, a driver can tap **Offer a flash discount** instead:

1. Choose the area you're heading to, **10%**, **20%** or **30% off**, and how long to wait (30, 45
   or 60 minutes). Tick "I'm still at IAH" first. One listing at a time; you need to be available.
2. Riders booking from that airport see "Empty car leaving IAH for Katy · save 20%" with the price
   and the time it ends. No driver name, car or location is shown. **Use this** fills in the booking.
3. Every waiting request from that airport to that area with a pickup before the listing ends gets
   your offer at the discounted rate-card fare, marked **Flash discount**. That includes requests
   already waiting when you list and new ones as they're booked. All the usual checks still apply.
4. The first rider to accept takes it. Your other flash offers are withdrawn and the listing ends.
   You can also tap **End listing** at any time. You keep the whole discounted fare.

If you can't take a ride right now (offline, or another booking in the way), the listing is paused
and riders don't see it.

## Shared rides (quick demo)

Like flights: **Nonstop**, **Up to 1 stop · save 20%** or **Up to 2 stops · save up to 30%**, chosen
when booking (or later on a waiting request), plus what happens if no one matches: ride alone at the
regular fare, or cancel.

1. Riders match when they start in the same pickup area, go to the same place (same airport, or the
   same destination area for a city ride such as a restaurant or theater), have pickups within
   15 minutes, fit one car (seats and bags) and every rider's stop limit allows the group size.
   Test places have no map coordinates, so "nearby" means the same area here; production would use
   ~1-mile map cells (MATCH-08).
2. Each rider sees "Another rider near you is going to IAH around the same time. Share and pay $62.20
   instead of $77.75?" and taps **Share** or **No thanks** within 10 minutes. No names or addresses
   are shared. "No thanks" keeps that ride nonstop; no answer stops looking for that rider.
3. When everyone says yes, their private offers close and eligible drivers see one **Shared trip**
   with a fixed price: the sum of the riders' discounted fares (no commission, the airport fee once
   per car). The first driver to tap **Take shared trip** gets every ride.
4. Each rider keeps their own PIN, live status, messages and receipt. The driver sees "pick up 1st of
   2" on each ride and can carry the riders of one shared trip at the same time.

Wheelchair rides and rides with child seats or planned stops stay private. Stop looking: 45 minutes
before pickup, or 5 minutes after booking for a ride within the hour. Signed-in mode refuses sharing
for now: a shared trip has no per-rider payment hold yet (payments lane).

## Change a pickup time, and receipts

- **Change pickup time** (Trips): riders can move the pickup of a request that is waiting for
  offers, or of a booked ride before the driver starts driving. Drivers see the new time on open
  requests. An assigned driver must confirm it ("I can make …"); if they can't, they release the
  ride and it gets a replacement at the same price.
- **Receipt** (Trips → Past rides): every line of a completed ride, from the suggested fare and the
  driver's raise to each pass-through cost and the total. **Print or save as PDF** prints just the
  receipt.

## Trip link for family

On a booked or current ride, the rider opens **Share trip with family** → **Create trip link** and
sends the link (`/t/…`). Anyone with it sees the trip's progress, the pickup and drop-off areas, the
pickup time, the driver, car and plate, and the car on a small map while the driver shares live
location (signed-in mode). It never shows the rider's name, exact addresses, the PIN or prices. The
link stops working at drop-off or cancellation, when the rider stops sharing or makes a new link,
or after 12 hours. Only a digest of the link's secret is stored.

## How fares work (public rate card)

Open http://127.0.0.1:8081/rates (or **How fares work** on the Book screen). It shows the rate card
every suggested fare comes from: base, per mile, per minute and minimum per car type, the stop
charge, busy-time additions (+8%, never more than +20%), the driver's raise cap, each pass-through
cost, the driver subscription, and a worked example. Rate cards are versioned in
`backend/rate_cards.py` with an effective date: each ride records the card in effect when it was
booked and keeps it, offers record it too, and a new card is listed as coming before it applies.

## Where the money goes (public cost page)

Open http://127.0.0.1:8081/costs (or **Where the money goes** in Account). No sign-in needed. It
shows the monthly costs, the drivers' dues from the last 30 days (computed live from completed
trips with the subscription rule), how much of the costs they cover, and open bounties anyone can
pick up. Only totals are shown: no names, trips or per-driver amounts. In this test version the
budget and bounties are examples in `backend/ledger.py`, to be replaced with real quotes; the
"stop new bookings if underfunded" rule is a proposal and isn't enforced.

## Messages and test calls during a trip

On an assigned or in-progress trip, the rider (Trips) and the driver (Rides) can open **Message or
call your driver / rider**. Quick replies ("I'm here", "Where are you?") and short messages stay in
the app; phone numbers and emails typed into a message are hidden. **Call (test)** shows a masked
number from the fictional 555-01xx range and tells the other person a test call happened: no call
is placed in this version, and no one's real number is used. Sending closes when the trip ends;
messages stay readable for an hour. Works in the quick demo and in signed-in mode.

## Trip map and live location (signed-in mode)

Every assigned trip shows a map of the route. Open the same confirmed trip as the rider and the
driver in separate browser profiles (or one in `/app` and one in the phone app).

- **Driver:** Rides → **Share live location (test route)**. While the app is open, it sends a
  position every 3 seconds. In test mode the position comes from a simulator: the car starts about
  2.5 miles from the pickup, drives to it over about 4 minutes after **Start driving to pickup**,
  waits there after **I've arrived**, then follows the route during the trip. **Stop sharing live
  location** ends it at once. With the operator's device GPS switch on, **Share this phone's
  location** uses the phone's GPS instead, only while the screen is open.
- **Rider:** Trips shows the car on the map with a rough estimate, for example "About 6 min to your
  pickup · 2.9 mi". The estimate uses straight-line distance × 1.3 at 28 mph; it isn't live
  traffic. Riders can share one pickup point for up to 30 seconds with **Share sample pickup point**.

Sharing needs the person's consent each trip and expires after 30 minutes. A point older than 30
seconds disappears. A serious safety report, driver restriction or pickup change clears sharing.
Reviewers cannot read points. Location stays in the server's memory only and disappears on restart;
only the event, actor, trip and time enter the audit trail.

**Street map:** maps show a plain background by default. Turn on **Street map** in Account to load
OpenStreetMap streets underneath. It's off by default because each map picture request tells
OpenStreetMap the area of your trip. The route line is a modeled curve between area centers, not
turn-by-turn directions.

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
