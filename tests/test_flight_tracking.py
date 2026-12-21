# SPDX-License-Identifier: AGPL-3.0-only
"""Flight tracking: lookup at booking, pickups that follow late flights, clashes and cancellations."""
import unittest
from datetime import datetime, timedelta, timezone

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket

NOW = datetime(2026, 12, 21, 14, 2, tzinfo=timezone.utc)
TODAY = "2026-12-21"


class FlightTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.m = CommunityMarket(clock=lambda: self.now)
        self.n = 0

    def call(self, who, method, path, body=None):
        return self.m.dispatch(method, path, DEMO_ACTORS[who], body)[1]

    def refused(self, who, method, path, body=None):
        with self.assertRaises(Problem) as ctx:
            self.m.dispatch(method, path, DEMO_ACTORS[who], body)
        return ctx.exception

    def lookup(self, number, international=False):
        return self.call("rider-a", "POST", "/flights/lookup", {"airline": "RG", "number": number, "date": TODAY,
                         "airport": "IAH", "international": international})

    def book(self, number, pickup=None, who="rider-a"):
        self.n += 1
        found = self.lookup(number)
        made = self.call(who, "POST", "/itineraries", {
            "request_id": f"itin-flight-{self.n:03d}", "origin_id": "v1-iah-0", "destination_id": "v1-katy-0",
            "pickup_at": pickup or found["suggested_pickup_at"], "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1,
            "flight": {"airline": "RG", "number": number, "date": TODAY}})
        return made["ride_ids"][0]

    def ride(self, rid, who="rider-a"):
        return next(r for r in self.call(who, "GET", "/requests") if r["id"] == rid)

    def assign(self, rid, driver="driver-a"):
        invite = next(i for i in self.call(driver, "GET", "/invitations") if i["request_id"] == rid) \
            if any("request_id" in i for i in self.call(driver, "GET", "/invitations")) else None
        if invite is None:
            iid = next(i["id"] for i in self.m._invites.values() if i["request"] == rid and i["driver"] == driver and i["active"])
        else:
            iid = invite["invitation_id"]
        offer = self.call(driver, "POST", f"/invitations/{iid}/bid", {"request_id": "bid-" + rid[:20], "driver_fare_cents": 7000})
        self.call("rider-a", "POST", f"/requests/{rid}/accept", {"offer_id": offer["offer_id"]})

    def test_lookup_suggests_the_pickup_and_only_test_flights_work(self):
        on_time = self.lookup("400")
        self.assertEqual((on_time["status"], on_time["walk_minutes"]), ("SCHEDULED", 20))
        self.assertEqual(datetime.fromisoformat(on_time["suggested_pickup_at"]) - datetime.fromisoformat(on_time["scheduled_arrival"]), timedelta(minutes=20))
        self.assertEqual(self.lookup("400", international=True)["walk_minutes"], 60)
        self.assertEqual(self.refused("rider-a", "POST", "/flights/lookup", {"airline": "UA", "number": "1532", "date": TODAY,
                         "airport": "IAH", "international": False}).status, 409)
        self.assertEqual(self.refused("rider-a", "POST", "/flights/lookup", {"airline": "RG", "number": "abc", "date": TODAY,
                         "airport": "IAH", "international": False}).status, 400)

    def test_arrival_guide_is_marked_sample_and_follows_the_flight(self):
        domestic, abroad = self.lookup("400")["guide"], self.lookup("400", international=True)["guide"]
        self.assertTrue(domestic["sample"] and abroad["sample"], "test-mode doors and zones are never presented as real")
        self.assertEqual((domestic["walk_minutes"], abroad["walk_minutes"]), (20, 60))
        self.assertIn("terminal C", domestic["steps"][0])
        self.assertFalse(any("customs" in step for step in domestic["steps"]))
        self.assertTrue(any("customs" in step for step in abroad["steps"]))
        ride = self.ride(self.book("400"))
        self.assertEqual(ride["flight"]["guide"], domestic, "the booked ride carries the same guide")
        self.assertTrue(ride["flight"]["guide"]["meet_at"].startswith("Sample"))

    def test_a_flight_already_cancelled_cannot_be_booked(self):
        found = self.lookup("108")
        self.assertEqual(found["status"], "CANCELLED")
        with self.assertRaises(Problem):
            self.book("108")

    def test_pickup_cannot_be_before_the_rider_walks_out(self):
        found = self.lookup("300")
        early = (datetime.fromisoformat(found["scheduled_arrival"]) + timedelta(minutes=5)).isoformat()
        self.assertEqual(self.refused("rider-a", "POST", "/itineraries", {
            "request_id": "itin-flight-early", "origin_id": "v1-iah-0", "destination_id": "v1-katy-0", "pickup_at": early,
            "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 1, "flight": {"airline": "RG", "number": "300", "date": TODAY}}).status, 400)

    def test_a_late_flight_moves_the_pickup_and_tells_the_driver(self):
        rid = self.book("506")  # arrives in 5 hours, an hour late (known 4 hours before)
        self.assign(rid)
        first = self.ride(rid)
        self.assertEqual(first["flight"]["status"], "SCHEDULED")
        # Known an hour from now, but the first scheduled check is 3 hours before landing.
        self.now += timedelta(hours=1, minutes=10)
        self.assertEqual(self.ride(rid)["flight"]["status"], "SCHEDULED")
        self.now += timedelta(hours=1)
        later = self.ride(rid)
        self.assertEqual(later["flight"]["status"], "DELAYED")
        self.assertEqual(datetime.fromisoformat(later["pickup_at"]) - datetime.fromisoformat(first["pickup_at"]), timedelta(hours=1))
        self.assertEqual(later["flight"]["moved_from"], first["pickup_at"])
        self.assertTrue(later["pickup_change_pending"])
        # The driver confirms the new time as with any pickup change.
        self.call("driver-a", "POST", f"/requests/{rid}/ack-pickup", {"request_id": "ack-flight-01", "expected_version": later["version"]})
        self.assertFalse(self.ride(rid)["pickup_change_pending"])

    def test_small_delays_and_early_arrivals_do_not_move_the_pickup(self):
        small, early = self.book("305"), self.book("309")
        before = {r: self.ride(r)["pickup_at"] for r in (small, early)}
        self.now += timedelta(minutes=30)
        self.assertEqual(self.ride(small)["pickup_at"], before[small])
        e = self.ride(early)
        self.assertEqual(e["pickup_at"], before[early])
        self.assertIn("early_ready_at", e["flight"])

    def test_a_delay_that_clashes_with_the_next_ride_is_flagged(self):
        rid = self.book("507")  # arrives in 5 hours; 2.5 hours late, known an hour from now
        self.assign(rid)
        later = self.call("rider-b", "POST", "/itineraries", {
            "request_id": "itin-next-ride", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
            "pickup_at": (datetime.fromisoformat(self.ride(rid)["pickup_at"]) + timedelta(hours=1, minutes=30)).isoformat(),
            "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 0})["ride_ids"][0]
        iid = next(i["id"] for i in self.m._invites.values() if i["request"] == later and i["driver"] == "driver-a" and i["active"])
        offer = self.call("driver-a", "POST", f"/invitations/{iid}/bid", {"request_id": "bid-next-ride1", "driver_fare_cents": 7000})
        self.call("rider-b", "POST", f"/requests/{later}/accept", {"offer_id": offer["offer_id"]})
        self.now += timedelta(hours=2, minutes=10)   # inside the 3-hour checking window
        moved = self.ride(rid)
        self.assertTrue(moved["flight"]["clash"])
        self.assertEqual(self.refused("driver-a", "POST", f"/requests/{rid}/ack-pickup",
                         {"request_id": "ack-clash-001", "expected_version": moved["version"]}).status, 409)

    def test_a_cancelled_flight_holds_the_ride_until_the_new_flight(self):
        rid = self.book("508")  # cancelled; known an hour from now
        self.assign(rid)
        self.now += timedelta(hours=2, minutes=10)   # inside the 3-hour checking window
        held = self.ride(rid)
        self.assertEqual(held["flight"]["status"], "CANCELLED")
        self.assertTrue(self.m._flight_hold(rid))
        new = self.call("rider-a", "POST", f"/requests/{rid}/flight-change", {"request_id": "flight-chg-01",
                        "expected_version": held["version"], "flight": {"airline": "RG", "number": "600", "date": TODAY}})
        self.assertEqual(new["status"], "ASSIGNED")
        changed = self.ride(rid)
        self.assertEqual((changed["flight"]["number"], changed["flight"]["status"]), ("600", "SCHEDULED"))

    def test_the_flight_service_is_asked_on_a_schedule_not_every_request(self):
        rid = self.book("506")  # 5 hours out, an hour late
        self.assign(rid)
        calls = []
        real = self.m.FLIGHT_PROVIDER.status
        self.m.FLIGHT_PROVIDER.status = lambda f, now: calls.append(now) or real(f, now)
        try:
            for _ in range(8 * 60):          # 8 hours, a request every minute
                self.now += timedelta(minutes=1)
                self.ride(rid)
        finally:
            self.m.FLIGHT_PROVIDER.status = real
        f = self.m._requests[rid]["flight"]
        self.assertEqual(f["status"], "AT_GATE")
        self.assertIsNone(f["next_check_at"])   # tracking stops at the gate
        # 3 h before landing, every 30 min, every 15 min in the last hour: about a dozen lookups, not 480.
        self.assertLessEqual(len(calls), 14, calls)
        self.assertGreaterEqual(len(calls), 6)
        self.assertGreaterEqual(min(calls), datetime.fromisoformat(f["scheduled_arrival"]) - timedelta(hours=3))

    def test_no_show_waits_for_the_flight(self):
        rid = self.book("200")
        self.assign(rid)
        self.assertTrue(self.m._flight_hold(rid))
        self.now += timedelta(hours=2, minutes=30)
        self.assertEqual(self.ride(rid)["flight"]["status"], "AT_GATE")
        self.assertFalse(self.m._flight_hold(rid))

    def test_city_rides_have_no_flight_and_signed_in_mode_refuses(self):
        self.assertEqual(self.refused("rider-a", "POST", "/itineraries", {
            "request_id": "itin-city-flt", "origin_id": "v1-katy-0", "destination_id": "v1-downtown-0",
            "pickup_at": (self.now + timedelta(hours=3)).isoformat(), "return_at": None, "vehicle": "SEDAN", "seats": 1, "bags": 0,
            "flight": {"airline": "RG", "number": "300", "date": TODAY}}).status, 400)
        from backend.pilot_market import PilotMarket
        self.assertFalse(PilotMarket.FLIGHT_TRACKING)


if __name__ == "__main__":
    unittest.main()
