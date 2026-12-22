# SPDX-License-Identifier: AGPL-3.0-only
"""Play one ride from booking to drop-off against a running demo server, for a live demo.

Start the demo server (python community_local.py), open http://127.0.0.1:8081/app as
Rider A on the Trips tab, then run:

    python scripts/demo_trip.py            # pauses 8 seconds between steps
    python scripts/demo_trip.py --pause 15 --port 8081

Driver A bids, Rider A accepts, the driver heads over ("Driver arriving in N min"),
arrives, checks the PIN, drives, and drops off; the rider's screen follows each step and
ends on the trip-complete card (rating, quick tip). Synthetic test accounts only.
"""
import argparse
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--pause", type=float, default=8.0, help="seconds between steps")
    ap.add_argument("--driver", default="driver-a")
    ap.add_argument("--approach", type=float, default=75.0,
                    help="seconds the driver spends on the way: the car moves on the map and the 2-minute alert fires")
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    tag = str(int(time.time()))
    n = [0]

    def call(actor, path, body=None):
        if body is not None and not path.endswith("/accept"):   # accept takes the offer id alone
            n[0] += 1
            body.setdefault("request_id", f"demo-{tag}-{n[0]:03d}")
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     method="GET" if body is None else "POST",
                                     headers={"Content-Type": "application/json", "X-Demo-Actor": actor})
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                return json.loads(res.read() or b"null")
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{path}: {e.code} {e.read().decode(errors='replace')[:300]}")

    def ride(rid):
        return next(r for r in call("rider-a", "/requests") if r["id"] == rid)

    def step(text):
        print("•", text, flush=True)
        time.sleep(args.pause)

    # Pickup a little ahead: the driver can't start before the booked time.
    lead = max(60, args.pause * 4, args.approach + args.pause * 3)
    pickup = datetime.now(timezone.utc) + timedelta(seconds=lead)
    out = call("rider-a", "/itineraries", {"origin_id": "v1-katy-0", "destination_id": "v1-iah-0", "pickup_at": pickup.isoformat(),
                                           "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
    rid = out["ride_ids"][0]
    step("Rider A booked Katy → IAH")
    # The first demo driver with a matching invitation offers. A driver who just finished a trip
    # is still booked for that trip's planned time, so the script moves on to the next one.
    offer = None
    for driver in [args.driver] + [d for d in ("driver-a", "driver-b") if d != args.driver]:
        for invite in call(driver, "/invitations"):
            if invite["direction"] == "TO_AIRPORT" and invite["zone"] == "Katy":
                call(driver, f"/invitations/{invite['invitation_id']}/bid", {"driver_fare_cents": invite["suggested_fare_cents"]})
                offers = call("rider-a", f"/requests/{rid}/offers")
                if offers:
                    offer, args.driver = offers[0], driver
                    break
        if offer:
            break
    if not offer:
        raise SystemExit("No demo driver is free for this trip. Stop the server, delete .rideguru/community.sqlite3 and start again.")
    call("rider-a", f"/requests/{rid}/accept", {"offer_id": offer["offer_id"]})
    step(f"{args.driver} offered; rider accepted: ride confirmed")
    call(args.driver, f"/requests/{rid}/driver-stage", {"expected_version": ride(rid)["version"], "stage": "EN_ROUTE"})
    print(f"• Driver on the way: arriving in {ride(rid).get('pickup_eta_min', '?')} min (the test car moves on the map)", flush=True)
    end = time.time() + args.approach
    while time.time() < end:
        time.sleep(min(15, max(0, end - time.time())))
        print(f"  … {ride(rid).get('pickup_eta_min', '?')} min away", flush=True)
    call(args.driver, f"/requests/{rid}/driver-stage", {"expected_version": ride(rid)["version"], "stage": "ARRIVED"})
    step("Driver arrived: the rider is told which car and plate to look for")
    call("rider-a", f"/requests/{rid}/rider-ready", {"state": "COMING_OUT"})
    step("Rider tapped \"I'm coming out\": the driver sees it")
    pin = call("rider-a", f"/requests/{rid}/issue-pin", {"expected_version": ride(rid)["version"], "identity_matched": True})["pin"]
    wait = (pickup - datetime.now(timezone.utc)).total_seconds() + 1
    if wait > 0:
        print(f"  (waiting {wait:.0f}s for the booked pickup time)", flush=True)
        time.sleep(wait)
    call(args.driver, f"/requests/{rid}/start", {"expected_version": ride(rid)["version"], "pin": pin})
    step(f"PIN checked; in the car: arriving at IAH in {ride(rid).get('dropoff_eta_min', '?')} min")
    call(args.driver, f"/requests/{rid}/complete", {"expected_version": ride(rid)["version"]})
    print("• Dropped off: the rider sees the trip-complete card (journey summary, invoice, rate, tip)")


if __name__ == "__main__":
    main()
