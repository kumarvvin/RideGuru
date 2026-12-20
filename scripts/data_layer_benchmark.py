# SPDX-License-Identifier: AGPL-3.0-only
"""How the SQLite data layer holds up as data grows. Synthetic data only, no network.

Seeds N fully completed rides through the real API (book, offer, accept, arrive, PIN,
start, complete), stores them with SQLiteMarket, then times everyday requests and checks
that the data survives a restart and a crash mid-request.

    python3 scripts/data_layer_benchmark.py 200 1000 3000
"""
import json, os, statistics, sys, tempfile, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.community_market import CommunityMarket, DEMO_ACTORS
from backend.community_store import SQLiteMarket

START = datetime(2027, 1, 4, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now


def call(m, who, method, path, body=None, ok=(200, 201)):
    status, data = m.dispatch(method, path, DEMO_ACTORS[who], body)
    if status not in ok:
        raise RuntimeError(f"{method} {path} -> {status}: {data}")
    return data


def one_ride(m, clock, n):
    rider, driver = ("rider-a", "driver-a") if n % 2 == 0 else ("rider-b", "driver-b")
    if n % 40 == 0:  # drivers renew their availability, which lasts up to 30 days
        for d in ("driver-a", "driver-b"):
            a = call(m, d, "GET", "/availability")
            call(m, d, "POST", "/availability", {"request_id": f"avail-{d}-{n:06d}", "available": True,
                 "until": (clock.now + timedelta(days=29)).isoformat(), "expected_version": a["version"]})
    pickup = clock.now + timedelta(minutes=90)
    route = [("v1-katy-0", "v1-iah-0"), ("v1-iah-0", "v1-katy-0")][n % 2]
    rid = call(m, rider, "POST", "/itineraries", {"request_id": f"seed-ride-{n:06d}", "origin_id": route[0], "destination_id": route[1],
               "pickup_at": pickup.isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})["ride_ids"][0]
    # Invitations don't show riders which ride is which; seeding looks it up directly.
    mine = {iid for iid, i in m._invites.items() if i["request"] == rid and i["driver"] == driver}
    invite = next(i for i in call(m, driver, "GET", "/invitations") if i["invitation_id"] in mine)
    call(m, driver, "POST", f"/invitations/{invite['invitation_id']}/bid", {"request_id": f"bid-key-{n:06d}", "driver_fare_cents": invite["suggested_fare_cents"]})
    offer = call(m, rider, "GET", f"/requests/{rid}/offers")[0]
    call(m, rider, "POST", f"/requests/{rid}/accept", {"offer_id": offer["offer_id"]})
    ver = lambda: next(r for r in call(m, rider, "GET", "/requests") if r["id"] == rid)["version"]
    clock.now = pickup - timedelta(minutes=3)
    for k, stage in enumerate(("EN_ROUTE", "ARRIVED")):
        call(m, driver, "POST", f"/requests/{rid}/driver-stage", {"request_id": f"stage{k}-{n:06d}", "expected_version": ver(), "stage": stage})
    pin = call(m, rider, "POST", f"/requests/{rid}/issue-pin", {"request_id": f"pin-key-{n:06d}", "expected_version": ver(), "identity_matched": True})["pin"]
    clock.now = pickup + timedelta(minutes=1)
    call(m, driver, "POST", f"/requests/{rid}/start", {"request_id": f"start-key-{n:06d}", "expected_version": ver(), "pin": pin})
    clock.now += timedelta(minutes=50)
    call(m, driver, "POST", f"/requests/{rid}/complete", {"request_id": f"end-key-{n:06d}", "expected_version": ver()})
    # The rider pays in the app (the default way to pay).
    call(m, driver, "POST", f"/requests/{rid}/request-payment", {"request_id": f"ask-key-{n:06d}"})
    call(m, rider, "POST", f"/requests/{rid}/pay", {"request_id": f"pay-key-{n:06d}"})
    clock.now += timedelta(minutes=5)


def seed(store, clock, target, done):
    """Grow the database to `target` completed rides in one transaction (seeding only)."""
    with store.transaction() as db:
        m, old, count = store.load(db)
        for n in range(done, target):
            one_ride(m, clock, n)
        store.save(db, m, old, count)


def timed(fn, repeat=15):
    vals = []
    for _ in range(repeat):
        t = time.perf_counter()
        fn()
        vals.append((time.perf_counter() - t) * 1000)
    vals.sort()
    return round(statistics.median(vals)), round(vals[int(len(vals) * .95) - 1])


def main(sizes):
    clock = Clock()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bench.sqlite3"
        store = SQLiteMarket(path, clock=clock)
        done, rows = 0, []
        for size in sizes:
            t = time.perf_counter()
            seed(store, clock, size, done)
            seed_s = time.perf_counter() - t
            done = size
            import sqlite3
            with sqlite3.connect(path) as c:
                entities = c.execute("SELECT count(*) FROM entities").fetchone()[0]
                events = c.execute("SELECT count(*) FROM audit").fetchone()[0]
            n = [0]

            def book():
                n[0] += 1
                store.dispatch("POST", "/itineraries", DEMO_ACTORS["rider-a"], {
                    "request_id": f"bench-ride-{size}-{n[0]:04d}", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                    "pickup_at": (clock.now + timedelta(hours=3, minutes=n[0])).isoformat(),
                    "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
            row = {"rides": size, "entities": entities, "audit_events": events,
                   "db_mb": round(path.stat().st_size / 1e6, 1), "seed_s": round(seed_s, 1),
                   "rider_trips_ms": timed(lambda: store.dispatch("GET", "/requests", DEMO_ACTORS["rider-a"], None)),
                   "driver_invites_ms": timed(lambda: store.dispatch("GET", "/invitations", DEMO_ACTORS["driver-a"], None)),
                   "driver_calendar_ms": timed(lambda: store.dispatch("GET", "/business/calendar", DEMO_ACTORS["driver-a"], None)),
                   "book_ride_ms": timed(book, 10)}
            # Cancel the rides booked for timing so riders stay under the open-ride limit.
            for r in store.dispatch("GET", "/requests", DEMO_ACTORS["rider-a"], None)[1]:
                if r["status"] in ("REQUESTED", "RECOVERY_PENDING"):
                    store.dispatch("POST", f"/requests/{r['id']}/cancel", DEMO_ACTORS["rider-a"],
                                   {"request_id": f"cancel-{r['id'][:8]}", "expected_version": r["version"]})
            rows.append(row)
            print(json.dumps(row), flush=True)

        # Many people at once: 8 phones reading in parallel (each request takes the write lock).
        import concurrent.futures
        def read(k):
            t = time.perf_counter()
            who = ("rider-a", "rider-b", "driver-a", "driver-b")[k % 4]
            store.dispatch("GET", "/invitations" if who.startswith("driver") else "/requests", DEMO_ACTORS[who], None)
            return (time.perf_counter() - t) * 1000
        t0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            waits = sorted(pool.map(read, range(64)))
        print(json.dumps({"parallel_8": {"requests_per_s": round(64 / (time.perf_counter() - t0), 1),
                          "p50_ms": round(waits[32]), "p95_ms": round(waits[60])}}))

        # Durability: a fresh process view (new SQLiteMarket) sees every ride.
        again = SQLiteMarket(path, clock=clock)
        trips = again.dispatch("GET", "/requests", DEMO_ACTORS["rider-a"], None)[1]
        print(json.dumps({"restart_rider_a_rides": len(trips)}))

        # Crash mid-request: the operation raises after changing memory; nothing is half-saved.
        before = len(trips)
        def boom(m):
            call(m, "rider-a", "POST", "/itineraries", {"request_id": "crash-ride-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                 "pickup_at": (clock.now + timedelta(hours=6)).isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
            raise RuntimeError("simulated crash")
        try:
            again._execute("/itineraries", boom)
        except RuntimeError:
            pass
        after = len(again.dispatch("GET", "/requests", DEMO_ACTORS["rider-a"], None)[1])
        print(json.dumps({"crash_rolled_back": after == before}))


if __name__ == "__main__":
    main([int(x) for x in sys.argv[1:]] or [200, 1000])
