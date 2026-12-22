# SPDX-License-Identifier: AGPL-3.0-only
"""#113: a ride the owner entered is CONFIRMED only when it's really assigned to them."""
import unittest
from datetime import timedelta

from tests import test_driver_business as _base


class ProposalConfirm(_base.DriverBusinessTests):
    def propose(self, key, hours=5, **over):
        body = {"request_id": key, "rider_id": "rider-a", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
                "pickup_at": (self.now + timedelta(hours=hours)).isoformat(), "vehicle": "SEDAN", "seats": 1, "bags": 1,
                "fare_cents": None, **over}
        return self.call("driver-a", "POST", "/business/rides", body)

    def confirm(self, p, key):
        return self.call("rider-a", "POST", f"/ride-proposals/{p['id']}/confirm", {"request_id": key})

    def open_requests(self):
        return [r for r in self.m._requests.values() if r["status"] in ("REQUESTED", "RECOVERY_PENDING")]

    def test_outside_working_hours_is_refused_when_entered(self):
        self.open_business(start="06:00", end="09:00")
        self.join()
        err = self.refused("driver-a", "POST", "/business/rides", {
            "request_id": "prop-late-01", "rider_id": "rider-a", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
            "pickup_at": (self.now + timedelta(hours=5)).isoformat(), "vehicle": "SEDAN", "seats": 1, "bags": 1, "fare_cents": None})
        self.assertEqual(err.status, 409)
        self.assertIn("working hours", err.message)

    def test_rules_changed_after_entering_means_unavailable_not_confirmed(self):
        biz = self.open_business()
        self.join()
        p = self.propose("prop-chg-01")
        self.call("driver-a", "POST", "/business", {"request_id": "biz-000002", **_base.RULES, "start": "06:00", "end": "07:00",
                                                   "expected_version": self.call("driver-a", "GET", "/business")["version"]})
        done = self.confirm(p, "conf-chg-01")
        self.assertEqual(done["status"], "UNAVAILABLE")
        self.assertIn("working hours", done["unavailable_reason"])
        self.assertEqual((done["ride_ids"], self.open_requests()), ([], []))   # no orphan request, no one else invited
        self.assertEqual(self.confirm(p, "conf-chg-01")["status"], "UNAVAILABLE")   # same key, same answer
        self.assertEqual(self.refused("rider-a", "POST", f"/ride-proposals/{p['id']}/confirm", {"request_id": "conf-chg-02"}).status, 409)

    def test_daily_limit_reached_between_entering_and_confirming(self):
        self.open_business(max_rides_per_day=1)
        self.join()
        first, second = self.propose("prop-day-01", hours=4), self.propose("prop-day-02", hours=8)
        self.assertEqual(self.confirm(first, "conf-day-01")["status"], "CONFIRMED")
        done = self.confirm(second, "conf-day-02")
        self.assertEqual(done["status"], "UNAVAILABLE")
        self.assertIn("daily ride limit", done["unavailable_reason"])
        self.assertEqual(self.open_requests(), [])

    def test_xl_for_six_needs_an_xl_car_and_bags_must_fit(self):
        self.open_business()
        self.join()
        err = self.refused("driver-a", "POST", "/business/rides", {
            "request_id": "prop-xl-001", "rider_id": "rider-a", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
            "pickup_at": (self.now + timedelta(hours=5)).isoformat(), "vehicle": "XL", "seats": 6, "bags": 4, "fare_cents": None})
        self.assertEqual(err.status, 409)   # a supported class now, but Driver A's sedan isn't approved for it
        self.assertIn("your car", err.message)
        too_many_bags = self.refused("driver-a", "POST", "/business/rides", {
            "request_id": "prop-xl-002", "rider_id": "rider-a", "origin_id": "v1-katy-0", "destination_id": "v1-iah-0",
            "pickup_at": (self.now + timedelta(hours=5)).isoformat(), "vehicle": "XL", "seats": 6, "bags": 5, "fare_cents": None})
        self.assertEqual(too_many_bags.status, 400)

    def test_free_owner_is_confirmed_with_exactly_one_assigned_ride(self):
        self.open_business()
        self.join()
        done = self.confirm(self.propose("prop-ok-001"), "conf-ok-001")
        rides = [self.m._requests[r] for r in done["ride_ids"]]
        self.assertEqual(done["status"], "CONFIRMED")
        self.assertEqual([(r["status"], r["driver"]) for r in rides], [("ASSIGNED", "driver-a")])


for _name in [n for n in dir(_base.DriverBusinessTests) if n.startswith("test_")]:
    setattr(ProposalConfirm, _name, None)   # those run in test_driver_business


if __name__ == "__main__":
    unittest.main()
