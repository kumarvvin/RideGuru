# SPDX-License-Identifier: AGPL-3.0-only
"""30,000 rides a month: does the data layer still answer quickly after 6 months?

Synthetic data only, no network. Builds:
  * history: ARCHIVED rides (default 180,000) over 180 days, 300 drivers, 20,000 riders,
    copied from rides that really went through the app (book, offer, accept, PIN, start,
    complete, pay), with fresh IDs;
  * the live set: RECENT rides finished in the last 2 days (copies, with all their records)
    and UPCOMING real bookings from many riders, through the API.
Then times everyday requests, 8 users at once, a cold start and memory use.

    python3 scripts/data_layer_scale.py [archived] [recent] [upcoming]
"""
import json, os, random, re, resource, sqlite3, statistics, sys, tempfile, time, uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
import data_layer_benchmark as bench
from backend import community_market
from backend.community_market import DEMO_ACTORS
from backend.community_store import SQLiteMarket, UUID_RE, TUPLE_KEYS
from backend.ledger import local_day

community_market.MAX_OPEN_PER_RIDER = 10 ** 6   # many synthetic riders share the demo's limits
# Demo mode knows only its built-in identities; add synthetic riders and drivers (this script only).
for _n in range(20_000):
    DEMO_ACTORS.setdefault(f"rider-{_n:05d}", (f"rider-{_n:05d}", "passenger"))
for _n in range(300):
    DEMO_ACTORS.setdefault(f"driver-{_n:03d}", (f"driver-{_n:03d}", "driver"))
for _n in range(1, 100):
    DEMO_ACTORS.setdefault(f"rider-new-{_n:04d}", (f"rider-new-{_n:04d}", "passenger"))


def remap(text, mapping):
    return UUID_RE.sub(lambda m: mapping.setdefault(m.group(0), str(uuid.uuid4())), text)


def clone_rows(sats, mapping, n, driver, rider):
    """A template ride's records for copy n: fresh IDs, its own driver and rider, unique keys."""
    out = []
    for b, key, payload, owner, rid, status in json.loads(sats):
        key, payload = remap(key, mapping), remap(payload, mapping)
        for old, new in (("driver-a", driver), ("driver-b", driver), ("rider-a", rider), ("rider-b", rider)):
            key, payload = key.replace(old, new), payload.replace(old, new)
            owner = new if owner == old else owner
        if b in TUPLE_KEYS:
            k = json.loads(key)
            k[-1] = f"{k[-1]}-c{n}"
            key = json.dumps(k, separators=(",", ":"), sort_keys=True)
        out.append([b, key, payload, owner, remap(rid, mapping) if rid else rid, status])
    return out


def timed(fn, repeat=12):
    vals = []
    for _ in range(repeat):
        t = time.perf_counter(); fn(); vals.append((time.perf_counter() - t) * 1000)
    vals.sort()
    return {"p50_ms": round(statistics.median(vals), 1), "p95_ms": round(vals[int(len(vals) * .95) - 1], 1)}


def main(archived=180_000, recent=2_000, upcoming=1_500):
    rnd = random.Random(7)
    clock = bench.Clock()
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "scale.sqlite3"
        store = SQLiteMarket(path, clock=clock)
        # 1. Real rides through the app, then let them age into the archive.
        bench.seed(store, clock, 24, 0)
        clock.now += timedelta(days=3)
        store.archive_now()
        db = sqlite3.connect(path)
        templates = db.execute("SELECT * FROM ride_archive WHERE satellites IS NOT NULL").fetchall()
        cols = [d[0] for d in db.execute("SELECT * FROM ride_archive LIMIT 1").description]
        t0 = time.perf_counter()
        # 2. History: archived copies across drivers, riders and days.
        rows = []
        for n in range(archived):
            row = dict(zip(cols, rnd.choice(templates)))
            mapping = {}
            driver, rider = f"driver-{n % 300:03d}", f"rider-{rnd.randrange(20_000):05d}"
            day = (clock.now - timedelta(days=1 + n * 180 / archived)).replace(microsecond=0)
            ride = json.loads(remap(row["ride"], mapping))
            ride.update(driver=driver, passenger=rider, pickup_at=day.isoformat(),
                        completed_at=(day + timedelta(minutes=50)).isoformat(), created_at=(day - timedelta(hours=2)).isoformat())
            sats = json.dumps(clone_rows(row["satellites"], mapping, n, driver, rider))
            rid = ride["id"]
            rows.append((rid, rid, rider, driver, "COMPLETED", ride["pickup_at"], ride["completed_at"],
                         local_day(ride["completed_at"]).isoformat(), row["collection"], row["collection_status"],
                         row["total_cents"], row["app_fee_cents"], row["owed_to_coop_cents"], row["driver_payout_cents"],
                         clock.now.isoformat(), json.dumps(ride, sort_keys=True, separators=(",", ":")), sats))
            if len(rows) == 5000:
                db.executemany("INSERT INTO ride_archive VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows); rows = []
        db.executemany("INSERT INTO ride_archive VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        # 3. Live: recent finished rides (copies with all their records) as entities.
        ents = db.execute("SELECT bucket,entity_key,payload,owner,ride_id,status FROM entities").fetchall()
        base = db.execute("SELECT max(position) FROM entities").fetchone()[0] + 1
        hot = []
        for n in range(recent):
            row = dict(zip(cols, rnd.choice(templates)))
            mapping = {}
            ride = json.loads(remap(row["ride"], mapping))
            when = (clock.now - timedelta(minutes=10 + n * 2880 / recent)).replace(microsecond=0)
            ride.update(passenger=f"rider-{rnd.randrange(20_000):05d}", driver=f"driver-{n % 300:03d}",
                        pickup_at=(when - timedelta(minutes=50)).isoformat(), completed_at=when.isoformat())
            hot.append(("_requests", ride["id"], json.dumps(ride, sort_keys=True, separators=(",", ":")),
                        ride["passenger"], ride["id"], "COMPLETED"))
            hot += [tuple(r) for r in clone_rows(row["satellites"], mapping, archived + n, ride["driver"], ride["passenger"])]
        db.executemany("INSERT INTO entities(bucket,entity_key,payload,owner,ride_id,status,position) VALUES(?,?,?,?,?,?,?)",
                       [(*h, base + i) for i, h in enumerate(hot)])
        db.execute("UPDATE store_generation SET n=n+1")
        db.commit()
        out["build_s"] = round(time.perf_counter() - t0, 1)
        # 4. Upcoming bookings from many riders, through the API.
        t0 = time.perf_counter()
        for n in range(upcoming):
            status, body = store.dispatch("POST", "/itineraries", (f"rider-{n:05d}", "passenger"), {
                "request_id": f"upcoming-ride-{n:06d}", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                "pickup_at": (clock.now + timedelta(hours=3, minutes=n * 7)).isoformat(),
                "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
            assert status == 201, body
        out["book_upcoming_s"] = round(time.perf_counter() - t0, 1)
        live = store._cache.m
        out["live_rides"] = len(live._requests)
        out["live_entities"] = sum(len(getattr(live, b)) for b in store.maps)
        out["archived_rides"] = db.execute("SELECT count(*) FROM ride_archive").fetchone()[0]
        out["db_mb"] = round(path.stat().st_size / 1e6)
        # 5. Everyday requests.
        n = [0]
        def book():
            n[0] += 1
            store.dispatch("POST", "/itineraries", (f"rider-new-{n[0]:04d}", "passenger"), {
                "request_id": f"timed-ride-{n[0]:06d}", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                "pickup_at": (clock.now + timedelta(days=2, minutes=n[0])).isoformat(),
                "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1})
        regular = f"rider-{rnd.randrange(20_000):05d}"
        out["requests"] = {
            "rider_trips (with history)": timed(lambda: store.dispatch("GET", "/requests", (regular, "passenger"), None)),
            "driver_invitations": timed(lambda: store.dispatch("GET", "/invitations", DEMO_ACTORS["driver-a"], None)),
            "driver_trip_history (600 trips)": timed(lambda: store.dispatch("GET", "/trip-history", ("driver-007", "driver"), None)),
            "book_a_ride": timed(book, 10),
            "public_books": timed(lambda: store.dispatch("GET", "/public/ledger", None, None), 6),
            "admin_overview": timed(lambda: store.dispatch("GET", "/admin/overview", DEMO_ACTORS["staff-admin"], None), 6),
            "background_tick": timed(lambda: store._execute("/dispatch-cycle", lambda m: (m._refresh(), (200, m.dispatch_cycle()))[1]), 6),
        }
        def read(k):
            t = time.perf_counter()
            who = (f"rider-{k:05d}", "passenger") if k % 2 else DEMO_ACTORS["driver-a"]
            store.dispatch("GET", "/requests" if k % 2 else "/invitations", who, None)
            return (time.perf_counter() - t) * 1000
        t0 = time.perf_counter()
        with ThreadPoolExecutor(8) as pool:
            waits = sorted(pool.map(read, range(400)))
        out["parallel_8_users"] = {"requests_per_s": round(400 / (time.perf_counter() - t0)),
                                   "p50_ms": round(waits[200], 1), "p95_ms": round(waits[380], 1)}
        t0 = time.perf_counter()
        cold = SQLiteMarket(path, clock=clock)
        cold.dispatch("GET", "/invitations", DEMO_ACTORS["driver-a"], None)
        out["cold_start_s"] = round(time.perf_counter() - t0, 2)
        out["peak_memory_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
        if os.environ.get("KEEP_DB"):
            import shutil
            shutil.copy(path, os.environ["KEEP_DB"])
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(*[int(x) for x in sys.argv[1:]])
