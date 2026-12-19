# SPDX-License-Identifier: AGPL-3.0-only
"""Drivers can take back an open offer (and send a new one) until the rider accepts."""
import unittest
from datetime import datetime, timedelta, timezone

from backend.app import Problem
from backend.community_market import DEMO_ACTORS, CommunityMarket


class WithdrawOffer(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.market = CommunityMarket(lambda: self.now)
        self.n = 0
        self.rid = self.call("rider-a", "/itineraries", {"origin_id": "v1-katy-0", "destination_id": "v1-iah-0", "return_at": None,
                             "pickup_at": (self.now + timedelta(hours=3)).isoformat(), "vehicle": "SEDAN", "seats": 1, "bags": 1})["ride_ids"][0]
        self.inv = self.call("driver-a", "/invitations")[0]

    def call(self, actor, path, body=None):
        self.n += 1
        if body is not None and not path.endswith("/accept"):
            body.setdefault("request_id", f"withdraw-test-{self.n:04d}")
        return self.market.dispatch("POST" if body is not None else "GET", path, DEMO_ACTORS[actor], body or {})[1]

    def offer(self, cents):
        return self.call("driver-a", f"/invitations/{self.inv['invitation_id']}/bid", {"driver_fare_cents": cents})

    def withdraw(self, actor="driver-a"):
        return self.call(actor, f"/invitations/{self.inv['invitation_id']}/withdraw", {})

    def test_withdraw_then_offer_again(self):
        self.offer(self.inv["max_fare_cents"])
        self.assertEqual(len(self.call("rider-a", f"/requests/{self.rid}/offers")), 1)
        self.assertEqual(self.withdraw()["status"], "WITHDRAWN")
        self.assertEqual(self.call("rider-a", f"/requests/{self.rid}/offers"), [], "rider no longer sees it")
        self.assertEqual(self.call("driver-a", "/invitations")[0]["my_offer"]["status"], "WITHDRAWN")
        self.assertEqual(self.withdraw()["status"], "WITHDRAWN", "repeat is harmless")
        again = self.offer(self.inv["suggested_fare_cents"])
        offers = self.call("rider-a", f"/requests/{self.rid}/offers")
        self.assertEqual([o["offer_id"] for o in offers], [again["offer_id"]])

    def test_cannot_withdraw_after_acceptance(self):
        o = self.offer(self.inv["suggested_fare_cents"])
        self.call("rider-a", f"/requests/{self.rid}/accept", {"offer_id": o["offer_id"]})
        with self.assertRaises(Problem) as err:
            self.withdraw()
        self.assertEqual(err.exception.status, 409)

    def test_a_withdrawn_offer_cannot_be_accepted(self):
        o = self.offer(self.inv["suggested_fare_cents"])
        self.withdraw()
        with self.assertRaises(Problem) as err:
            self.call("rider-a", f"/requests/{self.rid}/accept", {"offer_id": o["offer_id"]})
        self.assertEqual(err.exception.status, 409)

    def test_only_your_own_offer(self):
        self.offer(self.inv["suggested_fare_cents"])
        with self.assertRaises(Problem) as err:
            self.withdraw("driver-b")
        self.assertIn(err.exception.status, (403, 404))


if __name__ == "__main__":
    unittest.main()
