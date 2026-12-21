# SPDX-License-Identifier: AGPL-3.0-only
"""Riders see a driver's average rating on offers, but only once there are enough ratings to hide any one rider."""
from datetime import timedelta
import unittest

from tests.test_community_pilot import PilotTests


class OfferRating(PilotTests):
    def skip_ahead(self):
        self.now += timedelta(hours=4)  # pickups are 5 h out so the drive back from IAH never clashes
        for who in ("rider-test", "driver-test"):
            self.login(who)  # sessions time out when the clock jumps

    def rated_ride(self, rating):
        r = self.request(minutes=300)
        self.checkout(r, self.bid())
        self.skip_ahead()
        self.complete(r)
        self.feedback(r, rating=rating)

    def offer(self):
        r = self.request(minutes=300)
        self.bid()
        return self.get("rider-test", f"/requests/{r['id']}/offers")[0]

    def test_rating_hidden_until_three_then_averaged_in_tenths(self):
        self.approve()
        self.rated_ride(5)
        self.rated_ride(4)
        self.assertIsNone(self.offer()["driver_rating"], "two ratings could point at one rider")

    def test_rating_shown_from_three(self):
        self.approve()
        for stars in (5, 4, 4):
            self.rated_ride(stars)
        self.assertEqual(self.offer()["driver_rating"], {"average10": 43, "count": 3})

    def test_driver_ratings_of_riders_are_not_counted(self):
        self.approve()
        for _ in range(3):
            r = self.request(minutes=300)
            self.checkout(r, self.bid())
            self.skip_ahead()
            self.complete(r)
            self.feedback(r, who="driver-test", rating=1)
        self.assertIsNone(self.offer()["driver_rating"])


# Run only the tests above, not every inherited pilot test again.
for name in [n for n in vars(PilotTests) if n.startswith("test_")]:
    setattr(OfferRating, name, None)
del PilotTests, name

if __name__ == "__main__":
    unittest.main()
