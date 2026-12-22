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
    lead = max(60, args.pause * 4)
    pickup = datetime.now(timezone.utc) + timedelta(seconds=lead)
    out = call("rider-a", "/itineraries", {"origin_id": "v1-katy-0", "destination_id": "v1-iah-0", "pickup_at": pickup.isoformat(),
                                           "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
    rid = out["ride_ids"][0]
    step("Rider A booked Katy → IAH")
    invite = next(i for i in call(args.driver, "/invitations") if i["direction"] == "TO_AIRPORT")
    call(args.driver, f"/invitations/{invite['invitation_id']}/bid", {"driver_fare_cents": invite["suggested_fare_cents"]})
    offer = call("rider-a", f"/requests/{rid}/offers")[0]
    call("rider-a", f"/requests/{rid}/accept", {"offer_id": offer["offer_id"]})
    step("Driver offered; rider accepted: ride confirmed")
    call(args.driver, f"/requests/{rid}/driver-stage", {"expected_version": ride(rid)["version"], "stage": "EN_ROUTE"})
    step(f"Driver on the way: arriving in {ride(rid).get('pickup_eta_min', '?')} min")
    call(args.driver, f"/requests/{rid}/driver-stage", {"expected_version": ride(rid)["version"], "stage": "ARRIVED"})
    step("Driver arrived")
    pin = call("rider-a", f"/requests/{rid}/issue-pin", {"expected_version": ride(rid)["version"], "identity_matched": True})["pin"]
    wait = (pickup - datetime.now(timezone.utc)).total_seconds() + 1
    if wait > 0:
        print(f"  (waiting {wait:.0f}s for the booked pickup time)", flush=True)
        time.sleep(wait)
    call(args.driver, f"/requests/{rid}/start", {"expected_version": ride(rid)["version"], "pin": pin})
    step(f"PIN checked; in the car: arriving at IAH in {ride(rid).get('dropoff_eta_min', '?')} min")
    call(args.driver, f"/requests/{rid}/complete", {"expected_version": ride(rid)["version"]})
    print("• Dropped off: the rider sees the trip-complete card (rate, tip, receipt)")


if __name__ == "__main__":
    main()
