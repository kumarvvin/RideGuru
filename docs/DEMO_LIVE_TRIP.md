# Demo: a live trip, start to finish

This walks through one rider trip in the demo, from booking to rating. Everything uses synthetic test accounts and test cars.

## What the rider sees

1. **Ride confirmed.** The top card shows the driver, their car ("Gray 2024 Toyota Camry"), and their rating once three riders have rated them, or "New on RideGuru" until then.
2. **Driver arriving in N min.** The countdown starts when the driver taps *On the way*. It comes from the car's live position when the driver shares it (pilot server), and otherwise from the booked pickup time.
3. **Share trip, Safety, Message.** Share sends family a live link with the driver, car, plate and progress. Safety opens 911 and safety reporting. Message is masked chat.
4. **Progress.** The stepper runs Booked → On the way → Arrived → In ride → Done, with times.
5. **Driver and car.** The plate is shown large, so the rider can check it before getting in. The 6-digit PIN starts the ride.
6. **Arriving at IAH in N min.** The countdown during the ride.
7. **Trip complete.** This card shows:
   - the total, the route and where the money went (the driver's fare, pass-through fees at cost, and any tip);
   - star rating, private: the driver sees only their average;
   - quick tips (15%, 20%, 25% or a custom amount), all of which go to the driver;
   - "What went well" chips;
   - Done, plus links to the receipt and help.

The phone app (Trips tab) shows the same steps.

## Run it (Windows PowerShell)

```powershell
cd RideGuru
git fetch origin
git checkout claude/booking-fixes-c
git pull
python community_local.py
```

1. Open <http://127.0.0.1:8081/app>.
2. Pick **Rider A** (top right).
3. Open the **Trips** tab.

In a **second** PowerShell window, play the trip:

```powershell
cd RideGuru
python scripts/demo_trip.py --pause 10
```

The script books Katy → IAH, has Driver A accept, head over, arrive, check the PIN and drive, then drops off. The rider's screen updates by itself every few seconds. There is about a one-minute wait before "In ride", because a driver can't start before the booked pickup time. Use `--pause 15` for a slower walk-through.

To run the demo again from a clean slate, stop the server, delete `.rideguru\community.sqlite3` and start it again. You can also run the script again without resetting; each run books a new trip.

## Where it lives

| Part | File |
| --- | --- |
| Driver card, arrival estimates, demo ratings | `backend/trip_live.py` |
| Web: hero, actions, stepper, driver row, trip complete | `web/app.html` (`liveHero`, `stepper`, `driverRow`, `doneCard`) |
| Phone | `mobile/src/screens/LiveTrip.tsx` |
| Demo player | `scripts/demo_trip.py` |
| Tests | `tests/test_trip_live.py` |
