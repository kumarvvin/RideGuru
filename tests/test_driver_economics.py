# SPDX-License-Identifier: AGPL-3.0-only
"""Empty miles before a pickup: from the previous drop-off area, never from GPS."""
import unittest
from datetime import datetime, timedelta, timezone

from backend.community_market import DEMO_ACTORS, CommunityMarket
from backend.driver_economics import approach, miles_between


class EmptyMiles(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda: self.now)
        self.n = 0

    def call(self, actor, path, body=None):
        self.n += 1
        if body is not None and "request_id" not in body and path.endswith(("itineraries", "bid")):
            body["request_id"] = f"econ-test-{self.n:04d}"
        return self.market.dispatch("POST" if body is not None else "GET", path, DEMO_ACTORS[actor], body or {})[1]

    def book(self, rider, origin, dest, hours):
        return self.call(rider, "/itineraries", {"origin_id": origin, "destination_id": dest, "return_at": None, "vehicle": "SEDAN",
                         "seats": 1, "bags": 1, "pickup_at": (self.now + timedelta(hours=hours)).isoformat()})["ride_ids"][0]

    def test_distance_is_road_adjusted_straight_line(self):
        self.assertAlmostEqual(miles_between("Katy", "Katy"), 0)
        self.assertGreater(miles_between("IAH", "Downtown"), 10)

    def test_from_previous_drop_off(self):
        rid = self.book("rider-a", "v1-katy-0", "v1-iah-0", 1)
        inv = self.call("driver-a", "/invitations")[0]
        self.assertNotIn("approach", inv, "no booked ride before it: start point unknown")
        self.call("driver-a", f"/invitations/{inv['invitation_id']}/bid", {"driver_fare_cents": inv["suggested_fare_cents"]})
        offer = self.call("rider-a", f"/requests/{rid}/offers")[0]
        self.call("rider-a", f"/requests/{rid}/accept", {"offer_id": offer["offer_id"]})
        self.book("rider-b", "v1-downtown-0", "v1-cypress-0", 4)
        later = self.call("driver-a", "/invitations")
        self.assertEqual(len(later), 1)
        self.assertEqual(later[0]["approach"]["from_area"], "IAH")
        self.assertEqual(later[0]["approach"]["miles10"], round(miles_between("IAH", "Downtown") * 1.3 * 10))

    def test_unknown_areas_give_nothing(self):
        a = {"direction": "CITY", "zone": "Katy", "destination_zone": "Nowhere", "pickup_at": self.now.isoformat()}
        b = {"direction": "CITY", "zone": "Katy", "destination_zone": "Cypress", "pickup_at": (self.now + timedelta(hours=3)).isoformat()}
        self.assertIsNone(approach([a], b, self.now + timedelta(hours=3)))


if __name__ == "__main__":
    unittest.main()
