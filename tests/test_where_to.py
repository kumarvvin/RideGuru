# SPDX-License-Identifier: AGPL-3.0-only
"""Book from any point: prices before booking, snapping to areas, Book now and Get offers."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket, breakdown
from backend.community_store import SQLiteMarket
from backend import places_geo

# Public places only (an airport terminal, a mall, a park); no home addresses in tests.
TERMINAL = {"lat": 29.9844, "lon": -95.3414, "label": "Bush Intercontinental Terminal D"}
KATY_MALL = {"lat": 29.7714, "lon": -95.8113, "label": "Katy Mills"}
KATY_PARK = {"lat": 29.7905, "lon": -95.8240, "label": "Katy City Park"}
DOWNTOWN = {"lat": 29.7520, "lon": -95.3580, "label": "Discovery Green"}
AUSTIN = {"lat": 30.2672, "lon": -97.7431, "label": "Austin"}


class WhereTo(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda: self.now)
        self.n = 0

    def call(self, actor, path, body=None):
        self.n += 1
        if body is not None and "request_id" not in body and not path.endswith(("/accept", "/quotes")):
            body["request_id"] = f"where-to-{self.n:04d}"
        return self.market.dispatch("POST" if body is not None else "GET", path, DEMO_ACTORS[actor], body if body is not None else {})[1]

    def book(self, rider="rider-a", a=KATY_MALL, b=TERMINAL, hours=2, mode=None, back=None):
        body = {"origin": a, "destination": b, "pickup_at": (self.now + timedelta(hours=hours)).isoformat(),
                "return_at": back and (self.now + timedelta(hours=back)).isoformat(), "vehicle": "SEDAN", "seats": 1, "bags": 1}
        if mode:
            body["price_mode"] = mode
        return self.call(rider, "/itineraries", body)["ride_ids"]

    def ride(self, rider, rid):
        return next(r for r in self.call(rider, "/requests") if r["id"] == rid)

    def test_points_snap_to_airports_and_areas(self):
        self.assertEqual(places_geo.area_of(TERMINAL), "IAH")
        self.assertEqual(places_geo.area_of(KATY_MALL), "Katy")
        self.assertEqual(places_geo.area_of(DOWNTOWN), "Downtown")
        with self.assertRaises(Problem):
            places_geo.area_of(AUSTIN)

    def test_quote_shows_book_now_and_offer_cap_before_booking(self):
        q = self.call("rider-a", "/quotes", {"pickup": KATY_MALL, "dropoff": TERMINAL, "pickup_at": None})
        self.assertEqual((q["from_area"], q["to_area"], q["direction"]), ("Katy", "IAH", "TO_AIRPORT"))
        sedan = q["options"][0]
        self.assertEqual(sedan["vehicle"], "SEDAN")
        self.assertEqual(sedan["book_now_total_cents"], breakdown(sedan["suggested_fare_cents"], "IAH", collection="IN_APP")["total_cents"])
        self.assertGreater(sedan["max_total_cents"], sedan["book_now_total_cents"])
        self.assertEqual(self.call("rider-a", "/requests"), [], "a quote books nothing")

    def test_book_now_goes_to_the_first_driver_who_accepts(self):
        rid, = self.book(mode="BOOK_NOW")
        r = self.ride("rider-a", rid)
        self.assertEqual((r["pickup_point"]["label"], r["dropoff_point"]["label"]), ("Katy Mills", "Bush Intercontinental Terminal D"))
        invite = next(i for i in self.call("driver-a", "/invitations") if i["zone"] == "Katy")
        self.assertEqual(invite["book_now_fare_cents"], r["book_now_fare_cents"])
        self.assertNotIn("Katy Mills", str(invite), "drivers see the area, not the address, before it's theirs")
        with self.assertRaises(Problem):
            self.call("driver-a", f"/invitations/{invite['invitation_id']}/bid", {"driver_fare_cents": invite["book_now_fare_cents"] + 500})
        self.call("driver-a", f"/invitations/{invite['invitation_id']}/bid", {"driver_fare_cents": invite["book_now_fare_cents"]})
        r = self.ride("rider-a", rid)
        self.assertEqual((r["status"], r["driver"], r["locked_pricing"]["driver_fare_cents"]), ("ASSIGNED", "driver-a", r["book_now_fare_cents"]))
        mine = next(x for x in self.call("driver-a", "/assignments") if x["id"] == rid)
        self.assertEqual(mine["pickup_point"]["label"], "Katy Mills", "the assigned driver gets the exact pickup")
        self.assertFalse([i for i in self.call("driver-b", "/invitations") if i["zone"] == "Katy"])

    def test_get_offers_works_as_before(self):
        rid, = self.book()
        invite = next(i for i in self.call("driver-a", "/invitations") if i["zone"] == "Katy")
        self.assertNotIn("book_now_fare_cents", invite)
        offer = self.call("driver-a", f"/invitations/{invite['invitation_id']}/bid", {"driver_fare_cents": invite["suggested_fare_cents"] + 300})
        self.assertEqual(self.ride("rider-a", rid)["status"], "REQUESTED", "the rider still chooses")
        self.call("rider-a", f"/requests/{rid}/accept", {"offer_id": offer["offer_id"]})
        self.assertEqual(self.ride("rider-a", rid)["status"], "ASSIGNED")

    def test_two_places_in_the_same_area_and_a_round_trip(self):
        out, back = self.book("rider-b", KATY_PARK, KATY_MALL, hours=2, back=5)
        a, b = self.ride("rider-b", out), self.ride("rider-b", back)
        self.assertEqual((a["direction"], a["zone"], a["destination_zone"]), ("CITY", "Katy", "Katy"))
        self.assertEqual((b["pickup_point"]["label"], b["dropoff_point"]["label"]), ("Katy Mills", "Katy City Park"))
        self.assertLess(a["distance_miles10"], 30)

    def test_bad_points_are_refused(self):
        for a, b in ((KATY_MALL, AUSTIN), (KATY_MALL, KATY_MALL), (TERMINAL, {"lat": 29.6454, "lon": -95.2789})):
            with self.assertRaises(Problem):
                self.book(a=a, b=b)
        with self.assertRaises(Problem):
            self.call("rider-a", "/quotes", {"pickup": {"lat": "x", "lon": 1}, "dropoff": TERMINAL, "pickup_at": None})

    def test_driver_history_keeps_areas_not_addresses(self):
        rid, = self.book(mode="BOOK_NOW", hours=1)
        invite = next(i for i in self.call("driver-a", "/invitations") if i["zone"] == "Katy")
        self.call("driver-a", f"/invitations/{invite['invitation_id']}/bid", {"driver_fare_cents": invite["book_now_fare_cents"]})
        self.now += timedelta(hours=1)
        version = lambda: self.ride("rider-a", rid)["version"]
        for stage in ("EN_ROUTE", "ARRIVED"):
            self.call("driver-a", f"/requests/{rid}/driver-stage", {"expected_version": version(), "stage": stage})
        pin = self.call("rider-a", f"/requests/{rid}/issue-pin", {"expected_version": version(), "identity_matched": True})["pin"]
        self.call("driver-a", f"/requests/{rid}/start", {"expected_version": version(), "pin": pin})
        self.now += timedelta(hours=1)
        self.call("driver-a", f"/requests/{rid}/complete", {"expected_version": version()})
        past = next(t for t in self.call("driver-a", "/trip-history") if t["id"] == rid)
        self.assertNotIn("pickup_point", past)
        self.assertEqual(self.ride("rider-a", rid)["pickup_point"]["label"], "Katy Mills", "the rider's own history keeps it")


class SavedWhereTo(WhereTo):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "demo.sqlite3"
        self.market = SQLiteMarket(self.path, lambda: self.now)

    def test_point_rides_survive_a_restart(self):
        out, back = self.book("rider-b", KATY_PARK, KATY_MALL, hours=2, back=5)
        self.market = SQLiteMarket(self.path, lambda: self.now)
        self.assertEqual(self.ride("rider-b", back)["dropoff_point"]["label"], "Katy City Park")


class SignedInMode(unittest.TestCase):
    def test_book_now_waits_for_payment_holds(self):
        from backend.pilot_market import PilotMarket
        self.assertFalse(PilotMarket.BOOK_NOW_ALLOWED)
        self.assertIn("SUV", PilotMarket.QUOTE_VEHICLES)


if __name__ == "__main__":
    unittest.main()
