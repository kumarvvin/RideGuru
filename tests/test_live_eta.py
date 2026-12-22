# SPDX-License-Identifier: AGPL-3.0-only
"""#109: a late driver never shows "1 min" for ever, and a replacement driver starts clean."""
import unittest
from datetime import datetime, timedelta

from tests import test_payment_choice as _base

class LiveEta(_base.PaymentChoice):
    def stage(self, rid, stage, driver="driver-a"):
        self.call(driver, f"/requests/{rid}/driver-stage", {"expected_version": self.ride(rid)["version"], "stage": stage})

    def en_route(self, minutes_before=10):
        rid = self.book(hours=6)
        self.assign(rid)
        self.now = datetime.fromisoformat(self.ride(rid)["pickup_at"]) - timedelta(minutes=minutes_before)
        self.stage(rid, "EN_ROUTE")
        return rid

    def test_countdown_then_running_late_instead_of_one_minute(self):
        rid = self.en_route()
        seen = []
        for step in (0, 4, 8):
            self.now += timedelta(minutes=step - (seen[-1][0] if seen else 0))
            seen.append((step, self.ride(rid).get("pickup_eta_min")))
        self.assertEqual([m for _, m in seen], [10, 6, 2])
        self.now += timedelta(minutes=4)           # 2 minutes past the estimate: still "arriving"
        self.assertEqual(self.ride(rid)["pickup_eta_min"], 1)
        self.now += timedelta(minutes=45)          # long overdue, nothing new from the driver
        late = self.ride(rid)
        self.assertNotIn("pickup_eta_min", late)
        self.assertEqual(late["pickup_eta_status"], "DELAYED")
        self.assertNotIn("eta_source", late)
        self.assertEqual(late["status"], "ASSIGNED")   # the trip itself is unchanged
        self.stage(rid, "ARRIVED")
        self.assertNotIn("pickup_eta_status", self.ride(rid))

    def test_a_live_point_brings_the_estimate_back(self):
        rid = self.en_route()
        self.now += timedelta(minutes=60)
        katy = {"lat": 29.786, "lon": -95.824}
        self.market._shared_point = lambda r: katy   # stands in for the pilot's fresh shared location
        back = self.ride(rid)
        self.assertNotIn("pickup_eta_status", back)
        self.assertEqual(back["eta_source"], "LIVE")
        self.assertGreaterEqual(back["pickup_eta_min"], 1)

    def test_replacement_driver_starts_without_the_last_drivers_readiness(self):
        rid = self.en_route(minutes_before=3)
        self.stage(rid, "ARRIVED")
        self.call("rider-a", f"/requests/{rid}/rider-ready", {"state": "AT_CAR"})
        self.assertEqual(self.ride(rid)["rider_ready"]["state"], "AT_CAR")
        self.now -= timedelta(hours=1)   # released well before pickup, so a replacement can be found
        self.call("driver-a", f"/requests/{rid}/release", {"expected_version": self.ride(rid)["version"], "reason": "VEHICLE_ISSUE"})
        invite = next(i for i in self.call("driver-b", "/invitations") if "replacement_driver_fare_cents" in i)
        self.call("driver-b", f"/invitations/{invite['invitation_id']}/replacement",
                  {"driver_fare_cents": invite["replacement_driver_fare_cents"], "expected_version": invite["expected_version"]})
        fresh = self.ride(rid)
        self.assertEqual((fresh["status"], fresh["driver"]), ("ASSIGNED", "driver-b"))
        self.assertNotIn("rider_ready", fresh)
        self.assertNotIn("rider_ready", self.market._request_view(self.market._requests[rid]))
        with self.assertRaises(Exception):   # the released driver can no longer move this trip on
            self.stage(rid, "EN_ROUTE", driver="driver-a")

    def test_old_readiness_left_in_a_store_is_not_shown_to_a_new_driver(self):
        rid = self.en_route(minutes_before=3)
        self.market._requests[rid]["rider_ready"] = {"state": "AT_CAR", "at": self.now.isoformat(), "driver": "driver-b"}
        self.assertNotIn("rider_ready", self.ride(rid))


for _name in [n for n in dir(_base.PaymentChoice) if n.startswith("test_")]:
    setattr(LiveEta, _name, None)   # PaymentChoice's own tests run in test_payment_choice


if __name__ == "__main__":
    unittest.main()
