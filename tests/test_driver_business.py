# SPDX-License-Identifier: AGPL-3.0-only
"""Driver businesses: own customers, direct booking, owner-entered rides and the calendar."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket
from backend.community_store import SQLiteMarket
from backend.driver_business import code_for

NOW = datetime(2026, 12, 21, 14, 0, tzinfo=timezone.utc)  # Monday 8:00 a.m. in Houston
RULES = {"name": "Katy Airport Cars", "booking_days": 7, "notice_minutes": 120, "buffer_minutes": 15,
         "max_rides_per_day": 13, "marketplace": "OWN_ONLY", "workdays": [0, 1, 2, 3, 4, 5],
         "start": "04:00", "end": "21:00", "expected_version": 0}


class DriverBusinessTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.m = CommunityMarket(clock=lambda: self.now)

    def call(self, who, method, path, body=None):
        return self.m.dispatch(method, path, DEMO_ACTORS[who], body)[1]

    def refused(self, who, method, path, body=None):
        with self.assertRaises(Problem) as ctx:
            self.m.dispatch(method, path, DEMO_ACTORS[who], body)
        return ctx.exception

    def open_business(self, **changes):
        return self.call("driver-a", "POST", "/business", {"request_id": "biz-000001", **RULES, **changes})

    def join(self, rider="rider-a"):
        return self.call(rider, "POST", "/my-drivers", {"request_id": "join-" + rider, "code": code_for("driver-a")})

    def book(self, rider="rider-a", hours=5, policy="ONLY", key="itin-own-0001", **extra):
        pickup = (self.now + timedelta(hours=hours)).isoformat()
        body = {"request_id": key, "origin_id": "v1-katy-0", "destination_id": "v1-iah-0", "pickup_at": pickup,
                "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1, **extra}
        if policy:
            body.update(driver_id="driver-a", driver_policy=policy)
        made = self.call(rider, "POST", "/itineraries", body)
        return self.m._requests[made["ride_ids"][0]]

    def online(self, driver):
        version = self.call(driver, "GET", "/availability")["version"]
        self.call(driver, "POST", "/availability", {"request_id": "avail-" + driver, "available": True,
                  "until": (self.now + timedelta(days=2)).isoformat(), "expected_version": version})

    def invited(self, ride):
        return sorted(i["driver"] for i in self.m._invites.values() if i["request"] == ride["id"] and i["active"])

    def test_settings_are_validated_and_versioned(self):
        b = self.call("driver-a", "GET", "/business")
        self.assertFalse(b["enabled"])
        self.assertEqual(b["invite_code"], code_for("driver-a"))
        for bad in ({"booking_days": 8}, {"name": "x"}, {"start": "22:00"}, {"workdays": []}, {"marketplace": "ALL"}):
            with self.subTest(bad=bad):
                self.assertEqual(self.refused("driver-a", "POST", "/business", {"request_id": "biz-bad-01", **RULES, **bad}).status, 400)
        b = self.open_business()
        self.assertTrue(b["enabled"])
        self.assertEqual(b["version"], 1)
        self.assertEqual(self.refused("driver-a", "POST", "/business", {"request_id": "biz-000002", **RULES}).status, 409)

    def test_customers_join_by_code_and_only_customers_can_choose_the_driver(self):
        self.open_business()
        # Returned rather than raised, so the attempt counts towards the hourly limit (#116).
        self.assertEqual(self.m.dispatch("POST", "/my-drivers", DEMO_ACTORS["rider-a"], {"request_id": "join-bad-01", "code": "RG-000000"})[0], 404)
        self.assertEqual(self.refused("rider-b", "POST", "/itineraries", {
            "request_id": "itin-not-cust", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
            "pickup_at": (self.now + timedelta(hours=5)).isoformat(), "return_at": None, "vehicle": "SEDAN",
            "seats": 1, "bags": 1, "driver_id": "driver-a", "driver_policy": "ONLY"}).status, 409)
        mine = self.join()
        self.assertEqual([d["business_name"] for d in mine], ["Katy Airport Cars"])
        self.assertEqual([c["rider_id"] for c in self.call("driver-a", "GET", "/business/customers")], ["rider-a"])
        self.assertEqual(self.call("rider-a", "POST", "/my-drivers/driver-a/leave", {"request_id": "leave-0001"}), [])

    def test_only_this_driver_invites_only_the_owner_even_when_offline(self):
        self.open_business()
        self.join()
        ride = self.book()
        self.assertEqual(self.invited(ride), ["driver-a"])

    def test_this_driver_first_then_everyone(self):
        self.open_business(marketplace="FILL_GAPS")
        self.join()
        self.online("driver-b")
        ride = self.book(policy="FIRST")
        self.assertEqual(self.invited(ride), ["driver-a"])
        self.now += timedelta(minutes=11)
        self.m.dispatch("POST", "/dispatch-cycle", DEMO_ACTORS["reviewer"], {})
        self.assertIn("driver-b", self.invited(ride))

    def test_booking_window_and_notice(self):
        self.open_business(booking_days=3)
        self.join()
        self.assertIn("3 days", self.refused("rider-a", "POST", "/itineraries", {
            "request_id": "itin-far-0001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
            "pickup_at": (self.now + timedelta(days=4)).isoformat(), "return_at": None, "vehicle": "SEDAN",
            "seats": 1, "bags": 1, "driver_id": "driver-a", "driver_policy": "ONLY"}).message)
        self.assertIn("notice", self.refused("rider-a", "POST", "/itineraries", {
            "request_id": "itin-soon-001", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
            "pickup_at": (self.now + timedelta(minutes=60)).isoformat(), "return_at": None, "vehicle": "SEDAN",
            "seats": 1, "bags": 1, "driver_id": "driver-a", "driver_policy": "ONLY"}).message)

    def test_own_rides_only_keeps_marketplace_rides_away(self):
        self.open_business()
        self.online("driver-a")
        ride = self.book(rider="rider-b", policy=None, key="itin-market-1")
        self.assertNotIn("driver-a", self.invited(ride))

    def test_owner_enters_a_ride_and_the_rider_confirms(self):
        self.open_business()
        self.join()
        body = {"request_id": "prop-000001", "rider_id": "rider-a", "origin_id": "v1-iah-0", "destination_id": "v1-katy-0",
                "pickup_at": (self.now + timedelta(days=2)).isoformat(), "vehicle": "SEDAN", "seats": 1, "bags": 2, "fare_cents": None}
        self.assertEqual(self.refused("driver-a", "POST", "/business/rides", {**body, "request_id": "prop-0000x1", "rider_id": "rider-b"}).status, 409)
        p = self.call("driver-a", "POST", "/business/rides", body)
        self.assertEqual((p["status"], p["fare_cents"]), ("PROPOSED", p["suggested_cents"]))
        self.assertEqual([x["id"] for x in self.call("rider-a", "GET", "/ride-proposals")], [p["id"]])
        self.assertEqual(self.refused("rider-b", "POST", f"/ride-proposals/{p['id']}/confirm", {"request_id": "conf-000001"}).status, 404)
        done = self.call("rider-a", "POST", f"/ride-proposals/{p['id']}/confirm", {"request_id": "conf-000001"})
        ride = self.m._requests[done["ride_ids"][0]]
        self.assertEqual((done["status"], ride["status"], ride["driver"]), ("CONFIRMED", "ASSIGNED", "driver-a"))
        self.assertEqual(ride["locked_pricing"]["driver_fare_cents"], p["fare_cents"])
        self.assertEqual(self.refused("rider-a", "POST", f"/ride-proposals/{p['id']}/decline", {"request_id": "decl-000001"}).status, 409)

    def test_proposals_expire_and_can_be_withdrawn(self):
        self.open_business()
        self.join()
        base = {"rider_id": "rider-a", "origin_id": "v1-iah-0", "destination_id": "v1-katy-0",
                "pickup_at": (self.now + timedelta(days=1)).isoformat(), "vehicle": "SEDAN", "seats": 1, "bags": 0, "fare_cents": None}
        a = self.call("driver-a", "POST", "/business/rides", {"request_id": "prop-a-0001", **base})
        b = self.call("driver-a", "POST", "/business/rides", {"request_id": "prop-b-0001", **base})
        self.assertEqual(self.call("driver-a", "POST", f"/business/rides/{a['id']}/withdraw", {"request_id": "wd-0000001"})["status"], "WITHDRAWN")
        self.now += timedelta(hours=3)
        self.assertEqual({p["id"]: p["status"] for p in self.call("driver-a", "GET", "/business/rides")}[b["id"]], "EXPIRED")

    def test_calendar_shows_rides_requests_blocks_and_drive_time(self):
        self.open_business()
        self.join()
        self.book(hours=5)
        block = self.call("driver-a", "POST", "/business/blocks", {"request_id": "block-00001", "note": "lunch",
                          "start": (self.now + timedelta(hours=8)).isoformat(), "end": (self.now + timedelta(hours=9)).isoformat()})
        cal = self.call("driver-a", "GET", "/business/calendar")
        self.assertEqual(len(cal["days"]), 7)
        kinds = [x["kind"] for x in cal["days"][0]["items"]]
        self.assertEqual(kinds, ["REQUEST", "BLOCK"])
        # A blocked time keeps the owner's own customers out of it too.
        self.assertEqual(self.refused("driver-a", "POST", "/business/blocks", {"request_id": "block-00002", "note": "",
                         "start": (self.now + timedelta(hours=8)).isoformat(), "end": (self.now + timedelta(hours=40)).isoformat()}).status, 400)
        ride = self.book(hours=8, key="itin-blocked-1")
        self.assertEqual(self.invited(ride), [])
        self.call("driver-a", "POST", f"/business/blocks/{block['id']}/remove", {"request_id": "unblock-0001"})
        self.assertEqual([x["kind"] for x in self.call("driver-a", "GET", "/business/calendar")["days"][0]["items"]], ["REQUEST"])

    def test_daily_limit(self):
        self.open_business(max_rides_per_day=1)
        self.join()
        body = {"rider_id": "rider-a", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0", "vehicle": "SEDAN",
                "seats": 1, "bags": 0, "fare_cents": None}
        p = self.call("driver-a", "POST", "/business/rides", {"request_id": "prop-lim-01", **body, "pickup_at": (self.now + timedelta(hours=4)).isoformat()})
        self.call("rider-a", "POST", f"/ride-proposals/{p['id']}/confirm", {"request_id": "conf-lim-01"})
        ride = self.book(hours=9, key="itin-limit-01")
        self.assertEqual(self.invited(ride), [])

    def test_owner_notes_are_private(self):
        self.open_business()
        self.join()
        c = self.call("driver-a", "POST", "/business/customers/rider-a/note",
                      {"request_id": "note-000001", "note": "Two large bags", "tags": ["airport"], "expected_version": 1})
        self.assertEqual(c["note"], "Two large bags")
        self.assertNotIn("note", self.call("rider-a", "GET", "/my-drivers")[0])
        self.assertEqual(self.refused("driver-a", "POST", "/business/customers/rider-a/note",
                         {"request_id": "note-000002", "note": "x" * 201, "tags": [], "expected_version": 2}).status, 400)


class StorageAndModes(unittest.TestCase):
    def test_business_survives_restart_and_signed_in_mode_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.sqlite3"
            first = SQLiteMarket(path, mode="demo")
            first.dispatch("POST", "/business", DEMO_ACTORS["driver-a"], {"request_id": "biz-store-1", **RULES})
            first.dispatch("POST", "/my-drivers", DEMO_ACTORS["rider-a"], {"request_id": "join-store1", "code": code_for("driver-a")})
            again = SQLiteMarket(path, mode="demo")
            self.assertEqual(len(again.dispatch("GET", "/business/customers", DEMO_ACTORS["driver-a"], None)[1]), 1)
        from backend.pilot_market import PilotMarket
        self.assertFalse(PilotMarket.BUSINESS)


if __name__ == "__main__":
    unittest.main()
