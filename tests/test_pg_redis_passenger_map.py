# SPDX-License-Identifier: AGPL-3.0-only
"""#243 map-first passenger backend on real PostgreSQL 16 and Redis 7.

The map dataset here is the SYNTHETIC test fixture (tests/map_fixture.py), built by the real pipeline
and loaded by the real loader. Nearby cars come from real Redis presence and are re-authorized
against current PostgreSQL eligibility. Every ride uses the existing protected commands.
"""
from datetime import datetime, timedelta, timezone
import os
import secrets
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

import map_fixture
import test_pg_redis_dispatch as dispatch
from backend.houston_map import dataset as map_dataset
from backend.houston_map.tiles import Tiles, lonlat_to_tile
from backend.postgres_passenger_map import load_places
from backend.postgres_protected_preview import PostgresProtectedPreview
from backend.postgres_reservations import ReservationError

uid = dispatch.uid
IAH, KATY, STEP = map_fixture.IAH, map_fixture.KATY, map_fixture.STEP
# Points on the synthetic grids (the address nodes sit 0.0002 deg off each junction).
NORTH = {"lat": IAH[0] - STEP + 0.0002, "lon": IAH[1] - STEP + 0.0002, "label": "110 Fixture North Street 2"}
WEST = {"lat": KATY[0] + STEP + 0.0002, "lon": KATY[1] + 0.0002, "label": "120 Fixture West Street 4"}


def decode_mvt(data):
    """Minimal MVT reader for assertions: {layer: [{props}]}."""
    def varint(b, i):
        n = shift = 0
        while True:
            c = b[i]; i += 1
            n |= (c & 0x7F) << shift; shift += 7
            if c < 0x80:
                return n, i

    def fields(b):
        i, out = 0, []
        while i < len(b):
            key, i = varint(b, i)
            no, wire = key >> 3, key & 7
            if wire == 0:
                v, i = varint(b, i)
            else:
                n, i = varint(b, i); v = b[i:i + n]; i += n
            out.append((no, v))
        return out

    layers = {}
    for no, layer in fields(data):
        f = fields(layer)
        name = next(v for k, v in f if k == 1).decode()
        keys = [v.decode() for k, v in f if k == 3]
        values = [next(x for _, x in fields(v)) for k, v in f if k == 4]
        feats = []
        for k, feat in f:
            if k != 2:
                continue
            ff = fields(feat)
            raw = next((v for kk, v in ff if kk == 2), b"")
            tags, i = [], 0
            while i < len(raw):
                t, i = varint(raw, i); tags.append(t)
            props = {keys[tags[j]]: (values[tags[j + 1]].decode() if isinstance(values[tags[j + 1]], bytes)
                                     else values[tags[j + 1]]) for j in range(0, len(tags), 2)}
            feats.append(props)
        layers[name] = feats
    return layers


class PassengerMapTests(dispatch.CombinedDispatchTests):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mapdir = tempfile.mkdtemp(prefix="rg-map-")
        cls.manifest = map_fixture.dataset(cls.mapdir)
        cls.data = os.path.join(cls.mapdir, "data")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.mapdir, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.env = patch.dict(os.environ, {"RIDEGURU_MAP_DATA_DIR": self.data})
        self.env.start()
        self.addCleanup(self.env.stop)
        map_dataset._current.update(folder=None, dataset=None, error=None)
        self.addCleanup(map_dataset._current.update, folder=None, dataset=None, error=None)
        self.preview = PostgresProtectedPreview(self.connect, self.schema, self.geo, pickup_key=secrets.token_bytes(32))
        self.assertTrue(load_places(self.preview._db, map_dataset.current()))
        self.assertFalse(load_places(self.preview._db, map_dataset.current()))      # once per dataset
        self.rider_t, self.other_t = self.tokens[self.rider], self.tokens[self.other]
        self.driver_t = self.tokens[self.driver]

    def run_(self, action, body, token):
        return self.preview.execute(action, body, token=token)

    def err(self, code, fn):
        with self.assertRaises(ReservationError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)

    def lease(self, area="IAH", seconds=60):
        lease = self.dispatch.enable(self.driver_t, consent_seconds=120, online_seconds=seconds)
        lat, lon = dispatch.POINTS[area]
        obs = dispatch.geo_tests.observation(self.driver, self.schema, lat=lat, lon=lon, offset=-.1)
        self.assertEqual(self.dispatch.publish(self.driver_t, obs, epoch=lease["epoch"]), "UPDATED")

    def trip(self, token, start, pickup="IAH", dropoff="Katy"):
        ride = self.run_("request", {"key": uid(), "start": start.isoformat(),
                                     "end": (start + timedelta(hours=1)).isoformat(), "seats": 2}, token)["ride_id"]
        self.run_("set_pickup", {"ride_id": ride, "version": 1, "pickup": pickup, "mode": "NEARBY"}, token)
        self.run_("set_dropoff", {"ride_id": ride, "version": 1, "key": uid(), "dropoff": dropoff}, token)
        return ride

    def test_status_search_and_reverse(self):
        status = self.run_("map_status", {}, self.rider_t)
        self.assertEqual((status["available"], status["search"], status["routing"]), (True, True, True))
        self.assertEqual(status["source"], "SYNTHETIC TEST FIXTURE (not real streets)")
        self.assertEqual((status["license"], status["attribution"]), ("ODbL-1.0", "© OpenStreetMap contributors"))
        self.assertTrue(self.run_("map_status", {}, self.driver_t)["available"])
        # Places by name, street addresses by number first, each with its service area.
        terminal = self.run_("place_search", {"q": "fixture terminal", "near": None}, self.rider_t)["results"]
        self.assertEqual([(r["title"], r["precision"], r["area"]) for r in terminal],
                         [("Fixture Terminal A", "PLACE", "IAH")])
        self.assertEqual(terminal[0]["detail"], "Airport")
        found = self.run_("place_search", {"q": "120 Fixture West Street 4", "near": None}, self.rider_t)["results"]
        self.assertEqual(found[0]["title"], "120 Fixture West Street 4")
        self.assertEqual((found[0]["precision"], found[0]["area"]), ("ADDRESS", "Katy"))
        # Abbreviations and word prefixes match ("st" for street); unknown text finds nothing, honestly.
        self.assertEqual(self.run_("place_search", {"q": "110 fixture north st 2", "near": None},
                                   self.rider_t)["results"][0]["title"], "110 Fixture North Street 2")
        self.assertEqual(self.run_("place_search", {"q": "Nonexistent Plaza", "near": None}, self.rider_t)["results"], [])
        self.err("QUERY_TOO_SHORT", lambda: self.run_("place_search", {"q": "a", "near": None}, self.rider_t))
        self.err("FORBIDDEN", lambda: self.run_("place_search", {"q": "fixture", "near": None}, self.driver_t))
        self.err("INVALID_FIELDS", lambda: self.run_("place_search", {"q": "fixture"}, self.rider_t))
        # Reverse: a nearby address, else the nearest road's name; never an invented address.
        near = self.run_("place_reverse", {"point": {"lat": NORTH["lat"] + .0001, "lon": NORTH["lon"]}}, self.rider_t)
        self.assertEqual((near["title"], near["precision"], near["area"]), ("110 Fixture North Street 2",
                                                                           "NEAR_ADDRESS", "IAH"))
        t = .5      # half-way along the fixture expressway
        mid = self.run_("place_reverse", {"point": {"lat": IAH[0] + (KATY[0] - IAH[0]) * t + .0005,
                                                    "lon": IAH[1] + (KATY[1] - IAH[1]) * t}}, self.rider_t)
        self.assertEqual((mid["title"], mid["precision"]), ("Pinned location near Fixture Expressway", "PIN"))
        self.err("OUTSIDE_SERVICE_AREA", lambda: self.run_("place_reverse", {"point": {"lat": 31.0, "lon": -95}},
                                                           self.rider_t))

    def test_quote_route_and_nearby_cars_follow_authority(self):
        body = {"pickup": NORTH | {}, "dropoff": WEST | {}, "seats": 2}
        for b in (body["pickup"], body["dropoff"]):
            b.pop("label")
        q = self.run_("trip_quote", body, self.rider_t)
        self.assertEqual((q["pickup_area"], q["dropoff_area"]), ("IAH", "Katy"))
        route = q["route"]
        self.assertEqual(route["source"], "LOCAL_OSM_ROUTER")
        self.assertIn("no live traffic", route["basis"])
        self.assertGreater(route["distance_m"], 48000)                    # longer than the straight line
        self.assertLess(route["distance_m"], 60000)
        self.assertGreater(route["duration_s"], 1500)
        self.assertGreater(len(route["geometry"]), 10)
        self.assertIn("own fare offers", q["pricing"])
        # Zero eligible cars: an honest zero, no ETA.
        self.assertEqual((q["nearby"]["total"], q["nearby"]["areas"], q["nearby"]["eta"]), (0, [], None))
        # A real online lease at IAH: one anonymous car in that area, with a labelled ETA from the area.
        self.lease("IAH")
        cars = self.run_("nearby_cars", {"point": body["pickup"], "seats": 2}, self.rider_t)
        self.assertEqual([(a["area"], a["count"]) for a in cars["areas"]], [("IAH", 1)])
        self.assertNotIn("driver", str(cars).lower().replace("drivers", ""))       # no identity in the answer
        self.assertEqual(cars["eta"]["from_area"], "IAH")
        self.assertLessEqual(cars["eta"]["minutes_low"], 5)
        self.assertIn("centre of that car's service area", cars["eta"]["basis"])
        # Too few seats in that car: not counted. Far away: not counted.
        self.assertEqual(self.run_("nearby_cars", {"point": body["pickup"], "seats": 6}, self.rider_t)["total"], 0)
        self.assertEqual(self.run_("nearby_cars", {"point": {"lat": 29.31, "lon": -94.80}, "seats": 1},
                                   self.rider_t)["total"], 0)
        # Revoked: gone at once, even though Redis still holds the member until its TTL.
        self.dispatch.revoke(self.driver_t)
        self.assertEqual(self.run_("nearby_cars", {"point": body["pickup"], "seats": 2}, self.rider_t)["total"], 0)
        # Expired lease: gone.
        self.lease("IAH", seconds=1)
        time.sleep(1.2)
        self.assertEqual(self.run_("nearby_cars", {"point": body["pickup"], "seats": 2}, self.rider_t)["total"], 0)
        # Held: a driver holding a booking is not shown.
        self.lease("IAH")
        ride = self.trip(self.other_t, datetime.now(timezone.utc) + timedelta(minutes=30))
        self.assertEqual(self.run_("discover", {"ride_id": ride, "version": 1, "limit": 1}, self.other_t)["created"], 1)
        offer = self.run_("offer", {"ride_id": ride, "version": 1, "key": uid(), "fare_cents": 7000}, self.driver_t)
        self.run_("reserve", {"ride_id": ride, "version": 1, "key": uid(), "offer_id": offer["offer_id"]}, self.other_t)
        self.assertEqual(self.run_("nearby_cars", {"point": body["pickup"], "seats": 2}, self.rider_t)["total"], 0)
        # Redis down: degraded, not a made-up zero presented as fact.
        with patch.object(self.geo, "_eval", side_effect=OSError("down")):
            down = self.run_("nearby_cars", {"point": body["pickup"], "seats": 2}, self.rider_t)
        self.assertTrue(down["degraded"])
        self.assertFalse(down["available"])
        # Outside the service area, and too short a trip.
        self.err("OUTSIDE_SERVICE_AREA", lambda: self.run_("trip_quote", {"pickup": {"lat": 29.05, "lon": -96.25},
                 "dropoff": body["dropoff"], "seats": 1}, self.rider_t))
        self.err("TRIP_TOO_SHORT", lambda: self.run_("trip_quote", {"pickup": body["pickup"], "dropoff":
                 {"lat": body["pickup"]["lat"] + .001, "lon": body["pickup"]["lon"]}, "seats": 1}, self.rider_t))
        self.err("FORBIDDEN", lambda: self.run_("trip_quote", body, self.driver_t))

    def test_exact_places_lifecycle_and_who_sees_them(self):
        start = datetime.now(timezone.utc) + timedelta(seconds=4)
        ride = self.trip(self.rider_t, start)
        ctx = {"ride_id": ride, "version": 1}
        # A pickup outside the ride's own pickup area is refused by the database guard.
        self.err("PLACES_UNAVAILABLE", lambda: self.run_("set_places", {**ctx, "pickup": WEST, "dropoff": NORTH},
                                                         self.rider_t))
        self.err("NOT_FOUND", lambda: self.run_("set_places", {**ctx, "pickup": NORTH, "dropoff": WEST}, self.other_t))
        placed = self.run_("set_places", {**ctx, "pickup": NORTH, "dropoff": WEST}, self.rider_t)
        self.assertEqual((placed["pickup_area"], placed["dropoff_area"]), ("IAH", "Katy"))
        self.assertEqual(self.run_("set_places", {**ctx, "pickup": NORTH, "dropoff": WEST}, self.rider_t)["route"],
                         placed["route"])                                   # same values: idempotent
        self.err("PLACES_IMMUTABLE", lambda: self.run_("set_places", {**ctx, "pickup": NORTH | {"label": "Other"},
                                                                     "dropoff": WEST}, self.rider_t))
        with self.db.transaction() as c:
            c.execute(f'SELECT route_source,distance_m,pickup_label FROM "{self.schema}".ride_place WHERE ride_id=%s',
                      (ride,))
            self.assertEqual(c.fetchone(), ("LOCAL_OSM_ROUTER", placed["route"]["distance_m"], NORTH["label"]))
            with self.assertRaises(Exception):
                c.execute(f'UPDATE "{self.schema}".ride_place SET pickup_label=%s WHERE ride_id=%s', ("x", ride))
        mine = self.run_("ride_route", {"ride_id": ride}, self.rider_t)
        self.assertEqual((mine["pickup"]["label"], mine["dropoff"]["label"]), (NORTH["label"], WEST["label"]))
        self.assertEqual(mine["route"]["distance_m"], placed["route"]["distance_m"])
        self.err("NOT_FOUND", lambda: self.run_("ride_route", {"ride_id": ride}, self.other_t))
        # Drivers see nothing exact until the ride is theirs and assigned.
        self.lease("IAH")
        self.err("NOT_FOUND", lambda: self.run_("ride_route", {"ride_id": ride}, self.driver_t))
        self.assertEqual(self.run_("discover", {**ctx, "limit": 1}, self.rider_t)["created"], 1)
        offer = self.run_("offer", {**ctx, "key": uid(), "fare_cents": 7600}, self.driver_t)
        self.err("NOT_FOUND", lambda: self.run_("ride_route", {"ride_id": ride}, self.driver_t))
        self.run_("reserve", {**ctx, "key": uid(), "offer_id": offer["offer_id"]}, self.rider_t)
        self.err("NOT_FOUND", lambda: self.run_("ride_route", {"ride_id": ride}, self.driver_t))   # booked, not assigned
        self.run_("assign", {"ride_id": ride, "version": 2, "key": uid(), "vehicle_id": self.vehicle}, self.driver_t)
        assigned = self.run_("ride_route", {"ride_id": ride}, self.driver_t)
        self.assertEqual((assigned["pickup"]["label"], assigned["dropoff"], assigned["recorded"]),
                         (NORTH["label"], None, None))
        self.run_("arrive", {"ride_id": ride, "version": 3, "key": uid()}, self.driver_t)
        pin = self.run_("issue_pickup_pin", {"ride_id": ride, "version": 4, "key": uid()}, self.rider_t)["pin"]
        time.sleep(max(0, (start - datetime.now(timezone.utc)).total_seconds()) + .05)
        self.run_("start_ride", {"ride_id": ride, "version": 4, "key": uid(), "pin": pin}, self.driver_t)
        moving = self.run_("ride_route", {"ride_id": ride}, self.driver_t)
        self.assertEqual((moving["pickup"], moving["dropoff"]["label"]), (None, WEST["label"]))
        self.run_("complete_ride", {"ride_id": ride, "version": 5, "key": uid()}, self.driver_t)
        self.err("NOT_FOUND", lambda: self.run_("ride_route", {"ride_id": ride}, self.driver_t))
        self.assertEqual(self.run_("ride_route", {"ride_id": ride}, self.rider_t)["status"], "COMPLETED_TEST")

    def test_places_refused_once_invited(self):
        ride = self.trip(self.rider_t, datetime.now(timezone.utc) + timedelta(minutes=20))
        self.lease("IAH")
        self.assertEqual(self.run_("discover", {"ride_id": ride, "version": 1, "limit": 1}, self.rider_t)["created"], 1)
        self.err("PLACES_UNAVAILABLE", lambda: self.run_("set_places", {"ride_id": ride, "version": 1,
                                                         "pickup": NORTH, "dropoff": WEST}, self.rider_t))

    def test_without_map_data_everything_says_unavailable_and_booking_still_works(self):
        with patch.dict(os.environ, {"RIDEGURU_MAP_DATA_DIR": ""}):
            map_dataset._current.update(folder=None, dataset=None, error=None)
            status = self.run_("map_status", {}, self.rider_t)
            self.assertEqual((status["available"], status["reason"]), (False, "MAP_DATA_NOT_CONFIGURED"))
            self.assertEqual(len(status["areas"]), 11)                        # area booking remains possible
            search = self.run_("place_search", {"q": "fixture terminal", "near": None}, self.rider_t)
            self.assertEqual((search["available"], search["results"]), (False, []))
            q = self.run_("trip_quote", {"pickup": {"lat": NORTH["lat"], "lon": NORTH["lon"]},
                                         "dropoff": {"lat": WEST["lat"], "lon": WEST["lon"]}, "seats": 2}, self.rider_t)
            self.assertEqual(q["route"], {"unavailable": "MAP_DATA_NOT_CONFIGURED"})
            ride = self.trip(self.rider_t, datetime.now(timezone.utc) + timedelta(minutes=20))
            self.err("MAP_UNAVAILABLE", lambda: self.run_("set_places", {"ride_id": ride, "version": 1,
                                                          "pickup": NORTH, "dropoff": WEST}, self.rider_t))
            self.assertEqual(self.run_("passenger_ride", {"ride_id": ride}, self.rider_t)["status"], "REQUESTED")
            self.assertEqual(self.run_("ride_route", {"ride_id": ride}, self.rider_t)["places"], False)
            self.err("NOT_FOUND", lambda: self.run_("ride_route", {"ride_id": ride}, self.other_t))
        with patch.dict(os.environ, {"RIDEGURU_MAP_DATA_DIR": self.mapdir + "/missing"}):
            map_dataset._current.update(folder=None, dataset=None, error=None)
            self.assertEqual(self.run_("map_status", {}, self.rider_t)["reason"], "MAP_DATA_MISSING")

    def test_vector_tiles(self):
        tiles = Tiles(map_dataset.current())
        x, y = lonlat_to_tile(IAH[1], IAH[0], 15)
        layers = decode_mvt(tiles.tile(15, int(x), int(y)))
        names = {f.get("name") for f in layers["roads"]}
        self.assertIn("Fixture North Street 3", names)
        self.assertIn("Fixture Expressway", names)
        self.assertIn({"name": "Fixture Terminal A", "group": "airport"}, layers["labels"])
        x, y = lonlat_to_tile(IAH[1], IAH[0], 10)
        low = decode_mvt(tiles.tile(10, int(x), int(y)))
        self.assertEqual({f["class"] for f in low["roads"]}, {"motorway"})        # minor streets only zoomed in
        self.assertIsNone(tiles.tile(17, 0, 0))
        self.assertIsNone(tiles.tile(12, 99999, 0))


    def test_snap_is_wider_only_for_an_area_centre(self):
        from backend.houston_map import router
        ds = map_dataset.current()
        off = (IAH[0] + 0.012, IAH[1])                  # about 1.3 km north of the fixture streets
        with self.assertRaises(router.RouteError) as caught:
            router.snap(ds, *off)                       # a passenger's own pin: 250 m at most
        self.assertEqual(caught.exception.args[0], "NO_ROAD_NEARBY")
        self.assertLess(router.snap(ds, *off, max_m=4000)["distance_m"], 4000)
        route = router.route(ds, {"lat": off[0], "lon": off[1]}, {"lat": KATY[0], "lon": KATY[1]}, snap_a=4000)
        self.assertGreater(route["distance_m"], 40000)
        with self.assertRaises(router.RouteError):      # the far end is never widened
            router.route(ds, {"lat": KATY[0], "lon": KATY[1]}, {"lat": off[0], "lon": off[1]}, snap_a=4000)


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(PassengerMapTests(n) for n in (
        "test_status_search_and_reverse", "test_quote_route_and_nearby_cars_follow_authority",
        "test_exact_places_lifecycle_and_who_sees_them", "test_places_refused_once_invited",
        "test_without_map_data_everything_says_unavailable_and_booking_still_works", "test_vector_tiles", "test_snap_is_wider_only_for_an_area_centre"))


if __name__ == "__main__":
    unittest.main()
