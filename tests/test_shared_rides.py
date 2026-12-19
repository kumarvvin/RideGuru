# SPDX-License-Identifier: AGPL-3.0-only
"""Shared rides: opt in, match nearby riders, both say yes, one driver takes the whole trip."""
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket, EXTERNAL_FEES
from backend.shared_rides import shared_fare


class SharedRides(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda: self.now)
        self.n = 0

    def call(self, actor, path, body=None):
        self.n += 1
        if body is not None:
            body.setdefault("request_id", f"share-ride-{self.n:04d}")
        return self.market.dispatch("POST" if body is not None else "GET", path, DEMO_ACTORS[actor], body or {})[1]

    def book(self, rider, minutes=120, dest="v1-iah-0", seats=1, bags=1, vehicle="SEDAN", origin="v1-katy-0"):
        return self.call(rider, "/itineraries", {"origin_id": origin, "destination_id": dest, "return_at": None, "vehicle": vehicle,
                         "seats": seats, "bags": bags, "pickup_at": (self.now + timedelta(minutes=minutes)).isoformat()})["ride_ids"][0]

    def share(self, rider, rid, stops=1, fallback="RIDE_ALONE"):
        return self.call(rider, f"/requests/{rid}/share-ride", {"max_stops": stops, "if_no_match": fallback})

    def view(self, rider, rid):
        return next(r for r in self.call(rider, "/requests") if r["id"] == rid)

    def answer(self, rider, rid, yes=True):
        gid = self.view(rider, rid)["sharing"]["group_id"]
        return self.call(rider, f"/requests/{rid}/share-answer", {"group_id": gid, "accept": yes})

    def matched_pair(self):
        a, b = self.book("rider-a"), self.book("rider-b", minutes=130)
        self.share("rider-a", a)
        self.share("rider-b", b)
        return a, b

    def test_two_nearby_riders_are_offered_a_shared_price(self):
        a, b = self.matched_pair()
        va, vb = self.view("rider-a", a)["sharing"], self.view("rider-b", b)["sharing"]
        self.assertEqual((va["status"], va["riders"], va["discount_percent"]), ("PROPOSED", 2, 20))
        self.assertEqual(va["group_id"], vb["group_id"])
        self.assertEqual(va["your_fare_cents"], shared_fare(va["solo_fare_cents"], 2))
        self.assertEqual({va["pickup_order"], vb["pickup_order"]}, {1, 2})
        self.assertNotIn("rider-b", str(va), "riders never see each other")

    def test_both_say_yes_then_one_driver_takes_the_trip(self):
        a, b = self.matched_pair()
        self.answer("rider-a", a)
        self.assertEqual(self.call("driver-a", "/shared-trips"), [], "not offered until everyone says yes")
        self.answer("rider-b", b)
        self.assertEqual(self.call("rider-a", f"/requests/{a}/offers"), [], "private offers close")
        trips = self.call("driver-a", "/shared-trips")
        self.assertEqual(len(trips), 1)
        trip = trips[0]
        va, vb = self.view("rider-a", a)["sharing"], self.view("rider-b", b)["sharing"]
        self.assertEqual(trip["driver_total_cents"], va["your_fare_cents"] + vb["your_fare_cents"])
        self.assertGreater(trip["driver_total_cents"], trip["solo_fare_cents"])
        self.assertEqual((trip["riders"], trip["stops"], trip["from_area"], trip["to_area"]), (2, 1, "Katy", "IAH"))
        self.call("driver-a", f"/shared-trips/{trip['shared_trip_id']}/take", {})
        ra, rb = self.view("rider-a", a), self.view("rider-b", b)
        self.assertEqual((ra["status"], rb["status"], ra["driver"], rb["driver"]), ("ASSIGNED", "ASSIGNED", "driver-a", "driver-a"))
        self.assertTrue(ra["locked_pricing"]["shared"])
        fees = ra["locked_pricing"]["external_fee_cents"] + rb["locked_pricing"]["external_fee_cents"]
        self.assertEqual(fees, EXTERNAL_FEES["IAH"], "the airport fee is charged once per car")
        self.assertNotEqual(ra.get("schedule_status"), "CONFLICT", "a shared trip is one job in the driver's schedule")
        self.assertEqual(self.call("driver-b", "/shared-trips"), [])
        with self.assertRaises(Problem):
            self.call("driver-b", f"/shared-trips/{trip['shared_trip_id']}/take", {})

    def test_no_thanks_keeps_that_ride_nonstop_and_the_other_looks_again(self):
        a, b = self.matched_pair()
        self.answer("rider-b", b, yes=False)
        self.assertNotIn("sharing", self.view("rider-b", b))
        self.assertEqual(self.view("rider-a", a)["sharing"]["status"], "LOOKING")
        self.share("rider-b", b)  # opting in again doesn't re-pair with the declined ride
        self.assertEqual(self.view("rider-a", a)["sharing"]["status"], "LOOKING")

    def test_who_matches(self):
        a = self.book("rider-a")
        self.share("rider-a", a)
        far = self.book("rider-b", minutes=150)  # 30 minutes apart
        self.share("rider-b", far)
        self.assertEqual(self.view("rider-a", a)["sharing"]["status"], "LOOKING")
        self.share("rider-b", far, stops=0)
        other = self.book("rider-b", dest="v1-hou-0")  # another airport
        self.share("rider-b", other)
        self.assertEqual(self.view("rider-a", a)["sharing"]["status"], "LOOKING")
        self.share("rider-b", other, stops=0)
        big = self.book("rider-b", seats=4)  # 1 + 4 seats don't fit a sedan
        self.share("rider-b", big)
        self.assertEqual(self.view("rider-a", a)["sharing"]["status"], "LOOKING")

    def test_city_rides_to_the_same_place_match(self):
        a = self.book("rider-a", origin="v1-downtown-0", dest="v1-cypress-0")
        b = self.book("rider-b", origin="v1-downtown-0", dest="v1-cypress-0", minutes=125)
        self.share("rider-a", a)
        self.share("rider-b", b)
        self.assertEqual(self.view("rider-a", a)["sharing"]["status"], "PROPOSED")

    def test_three_riders_need_two_stops_each(self):
        a, b = self.book("rider-a"), self.book("rider-b", minutes=125)
        third = deepcopy(self.market._requests[b])
        third.update(id="00000000-0000-4000-8000-000000000003", passenger="rider-c")
        self.market._requests[third["id"]] = third
        self.share("rider-b", b, stops=2)
        third["sharing"] = {"max_stops": 2, "if_no_match": "RIDE_ALONE", "status": "LOOKING", "declined": []}
        self.share("rider-a", a, stops=2)
        va = self.view("rider-a", a)["sharing"]
        self.assertEqual((va["riders"], va["discount_percent"], va["extra_minutes_max"]), (3, 30, 20))

    def test_private_rides_stay_private(self):
        rid = self.book("rider-a")
        self.market._requests[rid]["wheelchair_accessible"] = True
        with self.assertRaises(Problem) as err:
            self.share("rider-a", rid)
        self.assertEqual(err.exception.status, 409)

    def test_no_match_rides_alone_or_cancels(self):
        alone, cancel = self.book("rider-a"), self.book("rider-b", dest="v1-hou-0")
        self.share("rider-a", alone)
        self.share("rider-b", cancel, fallback="CANCEL")
        self.now += timedelta(minutes=80)  # 45 minutes before pickup
        self.call("rider-a", "/requests")
        self.assertEqual(self.view("rider-a", alone)["sharing"]["status"], "NO_MATCH")
        self.assertEqual(self.view("rider-a", alone)["status"], "REQUESTED", "still gets private offers")
        self.assertEqual(self.view("rider-b", cancel)["status"], "CANCELLED")

    def test_answers_expire(self):
        a, b = self.matched_pair()
        self.answer("rider-a", a)
        self.now += timedelta(minutes=11)
        self.call("rider-a", "/requests")
        self.assertEqual(self.view("rider-a", a)["sharing"]["status"], "LOOKING", "said yes: keeps looking")
        self.assertEqual(self.view("rider-b", b)["sharing"]["status"], "NO_ANSWER", "didn't answer: stops looking")
        self.share("rider-b", b)
        self.assertEqual(self.view("rider-b", b)["sharing"]["status"], "PROPOSED", "turning it on again looks again")


    def test_each_rider_is_picked_up_and_dropped_off_with_their_own_pin(self):
        a, b = self.matched_pair()
        self.answer("rider-a", a)
        self.answer("rider-b", b)
        trip = self.call("driver-a", "/shared-trips")[0]
        self.call("driver-a", f"/shared-trips/{trip['shared_trip_id']}/take", {})
        pins = {}
        for rider, rid, minutes in (("rider-a", a, 121), ("rider-b", b, 10)):
            self.now += timedelta(minutes=minutes)  # at each pickup in turn
            for stage in ("EN_ROUTE", "ARRIVED"):
                self.call("driver-a", f"/requests/{rid}/driver-stage", {"expected_version": self.view(rider, rid)["version"], "stage": stage})
            pins[rid] = self.call(rider, f"/requests/{rid}/issue-pin", {"expected_version": self.view(rider, rid)["version"], "identity_matched": True})["pin"]
            self.call("driver-a", f"/requests/{rid}/start", {"expected_version": self.view(rider, rid)["version"], "pin": pins[rid]})
        for rider, rid in (("rider-a", a), ("rider-b", b)):
            self.call("driver-a", f"/requests/{rid}/complete", {"expected_version": self.view(rider, rid)["version"]})
            self.assertEqual(self.view(rider, rid)["status"], "COMPLETED")
        earned = sum(t["locked_pricing"]["driver_payout_cents"] for t in self.call("driver-a", "/trip-history") if t["status"] == "COMPLETED")
        self.assertEqual(earned, trip["driver_payout_cents"])


if __name__ == "__main__":
    unittest.main()
